"""Screens for invoices and credit notes."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ledgerax.bank.services import document_box
from ledgerax.books.chart import ensure_chart
from ledgerax.books.posting import PostingError
from ledgerax.books.tax import contact_rate_map
from ledgerax.catalog.services import sales_picker_data
from ledgerax.crm.models import Contact
from ledgerax.outbox.services import connected
from ledgerax.sales import services
from ledgerax.sales.credit import check_draft, credit_checks
from ledgerax.sales.forms import InvoiceForm, InvoiceLineFormSet, PaymentForm
from ledgerax.sales.layout import invoice_context
from ledgerax.sales.models import Invoice
from ledgerax.sales.payment_qr import awaits_payment, is_valid_iban
from ledgerax.sales.pdf import file_name, invoice_pdf
from ledgerax.sales.settings_views import may_edit_design
from ledgerax.vatschemes.checks import invoice_warnings
from ledgerax.web.access import company_view, shell
from ledgerax.web.templatetags.ui import eur

#: Status filter tabs on the list pages.
TABS = (
    ("", "All"),
    ("draft", "Drafts"),
    ("open", "Open"),
    ("overdue", "Overdue"),
    ("paid", "Paid"),
)


def _invoices(request: HttpRequest) -> QuerySet[Invoice]:
    """Invoices and credit notes of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset limited to ``request.company``.
    """
    return Invoice.objects.filter(company=request.company).select_related(  # type: ignore[attr-defined]
        "contact", "company"
    )


def _list(request: HttpRequest, kind: str, active: str) -> HttpResponse:
    """List invoices or credit notes with status tabs and a customer filter.

    Args:
        request: GET with optional ``status``, ``contact`` and ``q``.
        kind: ``invoice`` or ``credit_note``.
        active: Sidebar slug.

    Returns:
        The list page.
    """
    qs = _invoices(request).filter(kind=kind)
    status = request.GET.get("status", "")
    if status == "overdue":
        qs = qs.filter(status=Invoice.Status.OPEN, due_date__lt=dt.date.today())
    elif status:
        qs = qs.filter(status=status)
    contact = None
    if request.GET.get("contact", "").isdigit():
        contact = Contact.objects.filter(company=request.company, pk=request.GET["contact"]).first()  # type: ignore[attr-defined]
        qs = qs.filter(contact=contact)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(number__icontains=q) | Q(contact__name__icontains=q) | Q(reference__icontains=q)
        )
    docs = list(qs.prefetch_related("mails")[:500])
    context = {
        "documents": docs,
        "kind": kind,
        "tabs": TABS,
        "status": status,
        "contact": contact,
        "q": q,
        "total": sum((d.signed_total for d in docs if not d.is_draft), start=services.ZERO),
    }
    return shell(request, "sales/list.html", context, active)


@company_view("invoices")
def invoices(request: HttpRequest) -> HttpResponse:
    """List sales invoices.

    Args:
        request: The current request.

    Returns:
        The invoice list.
    """
    return _list(request, Invoice.Kind.INVOICE, "invoices")


@company_view("credit-notes")
def credit_notes(request: HttpRequest) -> HttpResponse:
    """List credit notes.

    Args:
        request: The current request.

    Returns:
        The credit note list.
    """
    return _list(request, Invoice.Kind.CREDIT_NOTE, "credit-notes")


def _customer_info(customers: QuerySet[Contact]) -> dict[str, dict[str, object]]:
    """What the form shows once a customer is picked: terms, language and credit check.

    Args:
        customers: The customers in the picker.

    Returns:
        Contact id (as text) to the details, for a JSON block on the page.
    """
    people = list(customers)
    checks = credit_checks(people)
    return {
        str(c.pk): {
            "terms": c.payment_terms_label,
            "days": c.payment_terms_days,
            "endOfMonth": c.payment_terms_basis == Contact.TermsBasis.END_OF_MONTH,
            "language": Contact.Language(c.document_language).label,
            "rating": checks[c.pk].label,
            "badge": checks[c.pk].badge,
            "open": eur(checks[c.pk].open_amount),
            "warnings": checks[c.pk].warnings(),
        }
        for c in people
    }


def _edit(request: HttpRequest, invoice: Invoice | None) -> HttpResponse:
    """Shared create/edit screen for a draft and its lines.

    Args:
        request: GET or POST.
        invoice: The draft to edit, or None to create one.

    Returns:
        The form, or a redirect to the draft after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    initial = {}
    if invoice is None and request.GET.get("contact", "").isdigit():
        initial["contact"] = request.GET["contact"]
    form = InvoiceForm(request.POST or None, instance=invoice, company=company, initial=initial)
    formset = InvoiceLineFormSet(
        request.POST or None, instance=invoice or Invoice(), form_kwargs={"company": company}
    )
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            doc = form.save(commit=False)
            if invoice is None:
                doc.company = company
                doc.account_id = company.account_id
            doc.save()
            formset.instance = doc
            formset.save()
            services.recalculate(doc)
        if "finalise" in request.POST:
            return _finalise(request, doc)
        messages.success(request, f"{doc} saved.")
        return redirect("sales:detail", pk=doc.pk)
    customers = Contact.objects.filter(company=company, is_customer=True, is_active=True)
    active = "credit-notes" if invoice and invoice.is_credit_note else "invoices"
    context = {
        "form": form,
        "formset": formset,
        "invoice": invoice,
        "contact_rates": contact_rate_map(company, customers, "sales"),
        "customer_info": _customer_info(customers),
        "item_data": sales_picker_data(company),
    }
    return shell(request, "sales/form.html", context, active)


@company_view("invoices")
def create(request: HttpRequest) -> HttpResponse:
    """Start a new draft invoice.

    Args:
        request: GET (``?contact=<id>`` preselects the customer) or POST.

    Returns:
        The form, or a redirect to the new draft.
    """
    return _edit(request, None)


@company_view("invoices")
def edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a draft invoice or credit note.

    Args:
        request: GET or POST.
        pk: Invoice id.

    Returns:
        The form; finalised documents redirect to their detail page.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    if not invoice.is_draft:
        messages.info(request, f"{invoice} is final. Create a credit note to correct it.")
        return redirect("sales:detail", pk=pk)
    return _edit(request, invoice)


@company_view("invoices")
def detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show an invoice with its totals, VAT, ledger posting and linked time.

    Args:
        request: The current request.
        pk: Invoice id.

    Returns:
        The detail page.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    lines = list(
        invoice.lines.select_related("revenue_account", "tax_rate").prefetch_related("time_entries")
    )
    mails = list(invoice.mails.select_related("sent_by"))
    can_email = connected() and not invoice.is_draft
    context = {
        "invoice": invoice,
        "lines": lines,
        "vat_rows": services.vat_breakdown(lines),
        "time_entries": sum(len(ln.time_entries.all()) for ln in lines),
        "payment_form": PaymentForm(initial={"date": dt.date.today()}),
        "credit_notes": invoice.credit_notes.all(),
        "credit": check_draft(invoice),
        "reminders": invoice.reminders.select_related("created_by", "mail"),
        "mails": mails,
        "mail_problem": mails[0] if mails and mails[0].has_problem else None,
        "can_email": can_email,
        "bank": None if invoice.is_draft else document_box(invoice),
        "qr_needs_iban": awaits_payment(invoice) and not is_valid_iban(invoice.company.iban),
    }
    active = "credit-notes" if invoice.is_credit_note else "invoices"
    return shell(request, "sales/detail.html", context, active)


@company_view("invoices")
def print_view(request: HttpRequest, pk: int) -> HttpResponse:
    """Printable invoice with every field Dutch law requires, with a link to the PDF file.

    Args:
        request: The current request.
        pk: Invoice id.

    Returns:
        A standalone page without the app shell.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    context = {
        **invoice_context(invoice),
        "invoice": invoice,
        "may_edit_design": may_edit_design(request),
    }
    return render(request, "sales/print.html", context)


@company_view("invoices")
def pdf(request: HttpRequest, pk: int) -> HttpResponse:
    """The invoice as a PDF file, the same one that goes with an e-mail.

    Args:
        request: The current request.
        pk: Invoice id.

    Returns:
        The file, shown in the browser.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    response = HttpResponse(invoice_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{file_name(invoice)}"'
    return response


def _finalise(request: HttpRequest, invoice: Invoice) -> HttpResponse:
    """Finalise a draft and report the outcome.

    Args:
        request: The current request.
        invoice: The draft.

    Returns:
        A redirect to the invoice (or back to the form on error).
    """
    credit = check_draft(invoice)
    try:
        invoice = services.finalise(invoice, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("sales:detail", pk=invoice.pk)
    messages.success(request, f"{invoice} is final and posted to the ledger.")
    if credit and credit.warnings:
        messages.warning(request, " ".join(credit.warnings))
    for warning in invoice_warnings(invoice):
        messages.warning(request, warning)
    return redirect("sales:detail", pk=invoice.pk)


@company_view("invoices")
@require_POST
def finalise(request: HttpRequest, pk: int) -> HttpResponse:
    """Number and post a draft.

    Args:
        request: POST.
        pk: Invoice id.

    Returns:
        A redirect to the invoice.
    """
    return _finalise(request, get_object_or_404(_invoices(request), pk=pk))


@company_view("invoices")
@require_POST
def pay(request: HttpRequest, pk: int) -> HttpResponse:
    """Record that an invoice was paid (or a credit note refunded).

    Args:
        request: POST with ``date``.
        pk: Invoice id.

    Returns:
        A redirect to the invoice.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    form = PaymentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter the payment date.")
    else:
        try:
            services.record_payment(invoice, form.cleaned_data["date"], request.user)  # type: ignore[arg-type]
            messages.success(request, f"Payment of {invoice} recorded.")
        except PostingError as exc:
            messages.error(request, str(exc))
    return redirect("sales:detail", pk=pk)


@company_view("invoices")
@require_POST
def credit(request: HttpRequest, pk: int) -> HttpResponse:
    """Start a credit note for a finalised invoice.

    Args:
        request: POST.
        pk: Invoice id.

    Returns:
        A redirect to the draft credit note's edit screen.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    try:
        note = services.create_credit_note(invoice)
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("sales:detail", pk=pk)
    messages.success(
        request, "Draft credit note created. Adjust the lines if you credit only part."
    )
    return redirect("sales:edit", pk=note.pk)


@company_view("invoices")
@require_POST
def delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a draft. Billed time on it becomes unbilled again.

    Args:
        request: POST.
        pk: Invoice id.

    Returns:
        A redirect to the list.
    """
    invoice = get_object_or_404(_invoices(request), pk=pk)
    if not invoice.is_draft:
        messages.error(request, "Only drafts can be deleted. Credit a final invoice instead.")
        return redirect("sales:detail", pk=pk)
    target = "sales:credit_notes" if invoice.is_credit_note else "sales:invoices"
    invoice.delete()
    messages.success(request, "Draft deleted.")
    return redirect(target)
