"""Screens for supplier bills and expenses."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.attachments import services as attachments
from ledgerax.bank.services import document_box
from ledgerax.books.chart import ensure_chart
from ledgerax.books.posting import PostingError
from ledgerax.books.tax import account_rate_map, contact_rate_map
from ledgerax.catalog.services import purchase_picker_data
from ledgerax.core.money import ZERO
from ledgerax.crm.models import Contact
from ledgerax.purchases import services
from ledgerax.purchases.forms import BillForm, BillLineFormSet, ExpenseForm, PaymentForm
from ledgerax.purchases.models import Bill, Expense
from ledgerax.web.access import company_view, shell

TABS = (
    ("", "All"),
    ("draft", "Drafts"),
    ("open", "To pay"),
    ("overdue", "Overdue"),
    ("paid", "Paid"),
)


def _bills(request: HttpRequest) -> QuerySet[Bill]:
    """Bills of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset with the supplier loaded.
    """
    return Bill.objects.filter(company=request.company).select_related("contact")  # type: ignore[attr-defined]


@company_view("bills")
def bills(request: HttpRequest) -> HttpResponse:
    """List supplier bills with status tabs.

    Args:
        request: GET with optional ``status``, ``contact`` and ``q``.

    Returns:
        The bill list.
    """
    qs = _bills(request)
    status = request.GET.get("status", "")
    if status == "overdue":
        qs = qs.filter(status=Bill.Status.OPEN, due_date__lt=dt.date.today())
    elif status:
        qs = qs.filter(status=status)
    contact = None
    if request.GET.get("contact", "").isdigit():
        contact = Contact.objects.filter(company=request.company, pk=request.GET["contact"]).first()  # type: ignore[attr-defined]
        qs = qs.filter(contact=contact)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(supplier_reference__icontains=q) | Q(contact__name__icontains=q))
    docs = list(qs[:500])
    context = {
        "bills": docs,
        "tabs": TABS,
        "status": status,
        "contact": contact,
        "q": q,
        "total": sum((b.total for b in docs if not b.is_draft), ZERO),
    }
    return shell(request, "purchases/bills.html", context, "bills")


def _edit_bill(request: HttpRequest, bill: Bill | None) -> HttpResponse:
    """Shared create/edit screen for a draft bill.

    Args:
        request: GET or POST.
        bill: The draft, or None to create one.

    Returns:
        The form, or a redirect to the bill.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    initial = {}
    if bill is None and request.GET.get("contact", "").isdigit():
        initial["contact"] = request.GET["contact"]
    form = BillForm(request.POST or None, instance=bill, company=company, initial=initial)
    formset = BillLineFormSet(
        request.POST or None, instance=bill or Bill(), form_kwargs={"company": company}
    )
    files = request.FILES.getlist("files")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        try:
            with transaction.atomic():
                doc = form.save(commit=False)
                if bill is None:
                    doc.company = company
                    doc.account_id = company.account_id
                doc.save()
                formset.instance = doc
                formset.save()
                services.recalculate(doc)
                if files:
                    attachments.add(doc, files, request.user)
        except ValidationError as exc:
            if bill is None:
                form.instance.pk = None
            form.add_error(None, exc.messages)
            return _bill_form(request, form, formset, bill)
        if "approve" in request.POST:
            return _approve(request, doc)
        messages.success(request, "Bill saved as draft.")
        return redirect("purchases:bill_detail", pk=doc.pk)
    return _bill_form(request, form, formset, bill)


def _bill_form(
    request: HttpRequest, form: BillForm, formset: Any, bill: Bill | None
) -> HttpResponse:
    """Render the bill form.

    Args:
        request: The current request.
        form: The bill header form.
        formset: The line formset.
        bill: The draft being edited, or None for a new bill.

    Returns:
        The form page.
    """
    company = request.company  # type: ignore[attr-defined]
    suppliers = Contact.objects.filter(company=company, is_supplier=True, is_active=True)
    context = {
        "form": form,
        "formset": formset,
        "bill": bill,
        "contact_rates": contact_rate_map(company, suppliers, "purchase"),
        "item_data": purchase_picker_data(company),
        "account_rates": account_rate_map(company),
        "accept": attachments.ACCEPT,
    }
    return shell(request, "purchases/bill_form.html", context, "bills")


@company_view("bills")
def bill_create(request: HttpRequest) -> HttpResponse:
    """Enter a new supplier bill.

    Args:
        request: GET (``?contact=<id>`` preselects the supplier) or POST.

    Returns:
        The form, or a redirect to the bill.
    """
    return _edit_bill(request, None)


@company_view("bills")
def bill_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a draft bill.

    Args:
        request: GET or POST.
        pk: Bill id.

    Returns:
        The form; approved bills redirect to their detail page.
    """
    bill = get_object_or_404(_bills(request), pk=pk)
    if not bill.is_draft:
        messages.info(request, "Approved bills can't be edited.")
        return redirect("purchases:bill_detail", pk=pk)
    return _edit_bill(request, bill)


@company_view("bills")
def bill_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show a bill with its lines, VAT and postings.

    Args:
        request: The current request.
        pk: Bill id.

    Returns:
        The detail page.
    """
    bill = get_object_or_404(_bills(request), pk=pk)
    context = {
        "bill": bill,
        "lines": bill.lines.select_related("expense_account"),
        "payment_form": PaymentForm(initial={"date": dt.date.today()}),
        "bank": None if bill.is_draft else document_box(bill),
    }
    return shell(request, "purchases/bill_detail.html", context, "bills")


def _approve(request: HttpRequest, bill: Bill) -> HttpResponse:
    """Approve a draft bill and report the outcome.

    Args:
        request: The current request.
        bill: The draft.

    Returns:
        A redirect to the bill.
    """
    try:
        services.approve_bill(bill, request.user)  # type: ignore[arg-type]
        messages.success(request, "Bill approved and posted to the ledger.")
    except PostingError as exc:
        messages.error(request, str(exc))
    return redirect("purchases:bill_detail", pk=bill.pk)


@company_view("bills")
@require_POST
def bill_approve(request: HttpRequest, pk: int) -> HttpResponse:
    """Approve (post) a draft bill.

    Args:
        request: POST.
        pk: Bill id.

    Returns:
        A redirect to the bill.
    """
    return _approve(request, get_object_or_404(_bills(request), pk=pk))


@company_view("bills")
@require_POST
def bill_pay(request: HttpRequest, pk: int) -> HttpResponse:
    """Record that a bill was paid.

    Args:
        request: POST with ``date``.
        pk: Bill id.

    Returns:
        A redirect to the bill.
    """
    bill = get_object_or_404(_bills(request), pk=pk)
    form = PaymentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter the payment date.")
    else:
        try:
            services.pay_bill(bill, form.cleaned_data["date"], request.user)  # type: ignore[arg-type]
            messages.success(request, "Payment recorded.")
        except PostingError as exc:
            messages.error(request, str(exc))
    return redirect("purchases:bill_detail", pk=pk)


@company_view("bills")
@require_POST
def bill_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a draft bill.

    Args:
        request: POST.
        pk: Bill id.

    Returns:
        A redirect to the list.
    """
    bill = get_object_or_404(_bills(request), pk=pk)
    if not bill.is_draft:
        messages.error(request, "Approved bills can't be deleted.")
        return redirect("purchases:bill_detail", pk=pk)
    bill.delete()
    messages.success(request, "Draft bill deleted.")
    return redirect("purchases:bills")


@company_view("expenses")
def expenses(request: HttpRequest) -> HttpResponse:
    """List expenses, newest first, with this month's total.

    Args:
        request: GET with optional ``q``.

    Returns:
        The expense list.
    """
    qs = Expense.objects.filter(company=request.company).select_related("expense_account", "user")  # type: ignore[attr-defined]
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(merchant__icontains=q) | Q(description__icontains=q))
    items = list(qs[:500])
    context = {
        "expenses": items,
        "q": q,
        "total": sum((e.gross_amount for e in items if not e.is_void), ZERO),
        "vat": sum((e.vat_amount for e in items if not e.is_void), ZERO),
    }
    return shell(request, "purchases/expenses.html", context, "expenses")


@company_view("expenses")
def expense_create(request: HttpRequest) -> HttpResponse:
    """Enter a receipt; it is posted to the ledger when saved.

    Args:
        request: GET or POST.

    Returns:
        The form, or a redirect to the expense list.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    form = ExpenseForm(request.POST or None, company=company)
    files = request.FILES.getlist("files")
    if request.method == "POST" and form.is_valid():
        expense = form.save(commit=False)
        expense.company = company
        expense.user = request.user
        try:
            attachments.check_files(files)
            with transaction.atomic():
                services.post_expense(expense, request.user)  # type: ignore[arg-type]
                if files:
                    attachments.add(expense, files, request.user)
        except (PostingError, ValidationError) as exc:
            expense.pk = None
            form.add_error(None, exc.messages if isinstance(exc, ValidationError) else str(exc))
        else:
            messages.success(
                request, f"Expense posted: {expense.gross_amount} incl. {expense.vat_amount} VAT."
            )
            return redirect("purchases:expenses")
    context = {
        "form": form,
        "account_rates": account_rate_map(company),
        "accept": attachments.ACCEPT,
    }
    return shell(request, "purchases/expense_form.html", context, "expenses")


@company_view("expenses")
def expense_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show an expense and its postings.

    Args:
        request: The current request.
        pk: Expense id.

    Returns:
        The detail page.
    """
    expense = get_object_or_404(
        Expense.objects.filter(company=request.company).select_related("expense_account"),  # type: ignore[attr-defined]
        pk=pk,
    )
    bank = document_box(expense) if expense.paid_from == Expense.PaidFrom.BANK else None
    context = {"expense": expense, "bank": bank}
    return shell(request, "purchases/expense_detail.html", context, "expenses")


@company_view("expenses")
@require_POST
def expense_void(request: HttpRequest, pk: int) -> HttpResponse:
    """Cancel an expense with a reversal posting.

    Args:
        request: POST.
        pk: Expense id.

    Returns:
        A redirect to the expense.
    """
    expense = get_object_or_404(Expense.objects.filter(company=request.company), pk=pk)  # type: ignore[attr-defined]
    try:
        services.void_expense(expense, request.user)  # type: ignore[arg-type]
        messages.success(request, "Expense voided; the posting was reversed.")
    except PostingError as exc:
        messages.error(request, str(exc))
    return redirect("purchases:expense_detail", pk=pk)
