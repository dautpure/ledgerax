"""Receipt inbox screens: the inbox with upload and camera, and the review screen."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from ledgerax.attachments import services as attachments
from ledgerax.books.chart import ensure_chart
from ledgerax.purchases.models import Bill, Expense
from ledgerax.receipts import ai_access, checks, inbound, services
from ledgerax.receipts.email_views import shown_address
from ledgerax.receipts.forms import (
    BookForm,
    LineFormSet,
    RejectForm,
    ReviewForm,
    lines_from,
    lines_initial,
    rate_data,
)
from ledgerax.receipts.models import Receipt
from ledgerax.receipts.suggest import find_supplier
from ledgerax.vatschemes.status import can_deduct_vat
from ledgerax.web.access import can_write, company_view, shell

#: Inbox tabs: key, label, statuses shown.
TABS = (
    ("open", "To review", (Receipt.Status.READING, Receipt.Status.TO_REVIEW)),
    ("booked", "Booked", (Receipt.Status.BOOKED,)),
    ("rejected", "Rejected", (Receipt.Status.REJECTED,)),
)


def _receipts(request: HttpRequest) -> QuerySet[Receipt]:
    """Receipts of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset.
    """
    return Receipt.objects.filter(company=request.company)  # type: ignore[attr-defined]


@company_view("receipts")
def inbox(request: HttpRequest) -> HttpResponse:
    """The receipt inbox: add receipts, and the list to review.

    Args:
        request: GET with optional ``tab``. An htmx request gets only the rows
            and the scan counter (the page polls them while receipts are being read).

    Returns:
        The inbox page, or its rows and scan counter.
    """
    tab = request.GET.get("tab", "open")
    statuses = dict((k, s) for k, _, s in TABS).get(tab)
    if statuses is None:
        tab, statuses = "open", TABS[0][2]
    qs = (
        _receipts(request)
        .filter(status__in=statuses)
        .select_related("contact", "uploaded_by", "inbound_email")
    )
    items = list(qs[:300])
    context: dict[str, Any] = {
        "receipts": items,
        "tab": tab,
        "reading": any(r.status == Receipt.Status.READING for r in items),
    }
    account = request.company.account  # type: ignore[attr-defined]
    context |= {
        "usage": services.scan_usage(account),
        "ai_on": ai_access.model_for(account) is not None,
    }
    if request.headers.get("HX-Request"):
        context["can_write"] = can_write(request)
        return render(request, "receipts/_refresh.html", context)
    base = _receipts(request)
    context |= {
        "tabs": [(k, label, base.filter(status__in=s).count()) for k, label, s in TABS],
        "ai_available": ai_access.available(),
        "ai_request": ai_access.open_request(account),
        "accept": attachments.ACCEPT,
        "address": shown_address(request.company) if can_write(request) else "",  # type: ignore[attr-defined]
        "email_connected": inbound.connected(),
    }
    return shell(request, "receipts/inbox.html", context, "receipts")


@company_view("receipts")
@require_POST
def upload(request: HttpRequest) -> HttpResponse:
    """Add photos, PDFs or e-invoices to the inbox.

    Args:
        request: POST with ``files`` and ``source`` (``camera`` or ``upload``).

    Returns:
        A redirect to the inbox.
    """
    files = request.FILES.getlist("files")
    if not files:
        messages.error(request, "Choose a photo, PDF or e-invoice first.")
        return redirect("receipts:inbox")
    source = (
        Receipt.Source.CAMERA if request.POST.get("source") == "camera" else Receipt.Source.UPLOAD
    )
    try:
        added = services.add_files(request.company, files, request.user, source)  # type: ignore[attr-defined,arg-type]
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("receipts:inbox")
    account = request.company.account  # type: ignore[attr-defined]
    ai_on = ai_access.model_for(account) is not None
    usage = services.scan_usage(account)
    n = len(added)
    messages.success(
        request,
        f"{n} receipt{'s' if n != 1 else ''} added."
        + (" Reading takes a few seconds." if ai_on else ""),
    )
    if usage.reached and ai_on:
        if usage.enforced:
            messages.warning(
                request,
                f"All {usage.limit} AI scans of your plan are used this month: new photos are kept "
                "but not read. E-invoices are still read.",
            )
        else:
            messages.warning(
                request,
                f"You have used {usage.used} of the {usage.limit} AI scans in your plan "
                "this month.",
            )
    return redirect("receipts:inbox")


@company_view("receipts")
@require_POST
def ask_ai(request: HttpRequest) -> HttpResponse:
    """Ask support to switch on AI reading for the account.

    Args:
        request: POST.

    Returns:
        A redirect to the inbox.
    """
    company = request.company  # type: ignore[attr-defined]
    if ai_access.available() and ai_access.model_for(company.account) is None:
        req = ai_access.ask(company, request.user)  # type: ignore[arg-type]
        messages.success(
            request, f"Request {req.number} sent. You see the answer under Help, Service requests."
        )
    return redirect("receipts:inbox")


def _next_open(request: HttpRequest, after: Receipt) -> Receipt | None:
    """The next receipt waiting for review, oldest first.

    Args:
        request: The current request.
        after: The receipt just handled.

    Returns:
        The next receipt, or None.
    """
    return (
        _receipts(request)
        .filter(status=Receipt.Status.TO_REVIEW)
        .exclude(pk=after.pk)
        .order_by("created_at", "id")
        .first()
    )


def _after(request: HttpRequest, receipt: Receipt) -> HttpResponse:
    """Go to the next receipt to review, or back to the inbox.

    Args:
        request: The current request.
        receipt: The receipt just handled.

    Returns:
        A redirect.
    """
    nxt = _next_open(request, receipt)
    if nxt is not None:
        return redirect("receipts:review", pk=nxt.pk)
    return redirect("receipts:inbox")


def _save(receipt: Receipt, form: ReviewForm, formset: Any) -> None:
    """Store the corrected details and lines on the receipt.

    Args:
        receipt: The receipt.
        form: Valid header form.
        formset: Valid line formset.
    """
    before = receipt.supplier_name
    receipt = form.save(commit=False)
    receipt.lines = lines_from(formset)
    if receipt.supplier_name != before or receipt.contact_id is None:
        receipt.contact = find_supplier(
            receipt.company, receipt.supplier_name, receipt.supplier_vat, receipt.supplier_kvk
        )
    receipt.save()


@company_view("receipts")
def review(request: HttpRequest, pk: int) -> HttpResponse:
    """Check what was read, correct it, and book or reject the receipt.

    Args:
        request: GET, or POST with ``action`` ``save`` or ``book``.
        pk: Receipt id.

    Returns:
        The review page, or a redirect after booking.
    """
    receipt = get_object_or_404(
        _receipts(request).select_related("contact", "bill", "inbound_email"), pk=pk
    )
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    editable = receipt.status == Receipt.Status.TO_REVIEW and can_write(request)
    post = request.POST if request.method == "POST" and editable else None
    # Before the form writes what was typed onto the receipt.
    initial = None if post else lines_initial(receipt)
    form = ReviewForm(post, instance=receipt)
    formset = LineFormSet(
        post,
        initial=initial,
        form_kwargs={"company": company},
        total=form.cleaned_data.get("total") if post and form.is_valid() else None,  # type: ignore[call-arg]
    )
    money_back = receipt.total is not None and receipt.total < 0  # Only a bill can hold this.
    default_kind = (
        Receipt.BookedAs.BILL
        if money_back or (receipt.due_date and not receipt.card_last4)
        else Receipt.BookedAs.EXPENSE
    )
    book_form = BookForm(post, initial={"kind": default_kind, "paid_from": Expense.PaidFrom.BANK})
    if post is not None and form.is_valid() and formset.is_valid():
        _save(receipt, form, formset)
        if request.POST.get("action") != "book":
            messages.success(request, "Saved.")
            return redirect("receipts:review", pk=pk)
        low = checks.low_confidence_fields(receipt)
        if not book_form.is_valid():
            messages.error(request, "Choose how to book it.")
        elif low and not book_form.cleaned_data["confirmed"]:
            messages.error(request, "Tick that you checked the highlighted fields, then book.")
        else:
            try:
                booked = services.book(
                    receipt,
                    request.user,  # type: ignore[arg-type]
                    kind=book_form.cleaned_data["kind"],
                    paid_from=book_form.cleaned_data["paid_from"] or Expense.PaidFrom.BANK,
                )
            except services.ReceiptError as exc:
                messages.error(request, str(exc))
            else:
                if isinstance(booked[0], Bill):
                    what = f"bill {booked[0].supplier_reference}"
                else:
                    what = f"{len(booked)} expense{'s' if len(booked) != 1 else ''}"
                messages.success(request, f"Booked as {what}.")
                return _after(request, receipt)
        receipt.refresh_from_db()
    elif post is not None:
        messages.error(request, "Correct the marked fields.")
    results = checks.run(receipt) if receipt.is_open else []
    expenses = list(receipt.expenses.select_related("expense_account"))  # type: ignore[attr-defined]
    context = {
        "receipt": receipt,
        "file": services.receipt_file(receipt),
        "form": form,
        "formset": formset,
        "rate_data": rate_data(company),
        "deducts_vat": can_deduct_vat(company, receipt.receipt_date or timezone.localdate()),
        "book_form": book_form,
        "reject_form": RejectForm(),
        "checks": results,
        "can_book": checks.can_book(results),
        "low": checks.low_confidence_fields(receipt),
        "has_duplicate": any(c.code == "duplicate" and c.level == "error" for c in results),
        "editable": editable,
        "expenses": expenses,
        "next_open": _next_open(request, receipt),
    }
    return shell(request, "receipts/review.html", context, "receipts")


@company_view("receipts")
@require_POST
def reject(request: HttpRequest, pk: int) -> HttpResponse:
    """Take a receipt out of the inbox without booking it.

    Args:
        request: POST with ``reason``.
        pk: Receipt id.

    Returns:
        A redirect to the next receipt or the inbox.
    """
    receipt = get_object_or_404(_receipts(request), pk=pk)
    form = RejectForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else "Other"
    try:
        services.reject(receipt, request.user, reason)  # type: ignore[arg-type]
    except services.ReceiptError as exc:
        messages.error(request, str(exc))
        return redirect("receipts:review", pk=pk)
    messages.success(request, f"Rejected ({reason.lower()}). The file is kept.")
    return _after(request, receipt)


@company_view("receipts")
@require_POST
def not_duplicate(request: HttpRequest, pk: int) -> HttpResponse:
    """Confirm a possible duplicate is a different receipt.

    Args:
        request: POST.
        pk: Receipt id.

    Returns:
        A redirect to the review page.
    """
    receipt = get_object_or_404(_receipts(request), pk=pk)
    services.not_duplicate(receipt, request.user)  # type: ignore[arg-type]
    messages.success(request, "Marked as not a duplicate.")
    return redirect("receipts:review", pk=pk)


@company_view("receipts")
@require_POST
def read_again(request: HttpRequest, pk: int) -> HttpResponse:
    """Read a receipt again.

    Args:
        request: POST.
        pk: Receipt id.

    Returns:
        A redirect to the inbox.
    """
    receipt = get_object_or_404(_receipts(request), pk=pk)
    try:
        services.read_again(receipt, request.user)  # type: ignore[arg-type]
    except services.ReceiptError as exc:
        messages.error(request, str(exc))
        return redirect("receipts:review", pk=pk)
    messages.success(request, "Reading it again.")
    return redirect("receipts:inbox")
