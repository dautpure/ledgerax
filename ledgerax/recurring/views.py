"""Screens for recurring invoices."""

from __future__ import annotations

from django.contrib import messages
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.books.chart import ensure_chart
from ledgerax.books.tax import contact_rate_map
from ledgerax.catalog.services import sales_picker_data
from ledgerax.core.money import ZERO, money
from ledgerax.quotes.models import Quote
from ledgerax.recurring import services
from ledgerax.recurring.forms import RecurringInvoiceForm, RecurringLineFormSet
from ledgerax.recurring.models import RecurringInvoice
from ledgerax.sales.models import Invoice
from ledgerax.sales.services import vat_breakdown
from ledgerax.web.access import company_view, shell


def _schedules(request: HttpRequest) -> QuerySet[RecurringInvoice]:
    """Recurring invoices of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset limited to ``request.company``.
    """
    return RecurringInvoice.objects.filter(
        company=request.company  # type: ignore[attr-defined]
    ).select_related("contact", "company")


@company_view("recurring")
def index(request: HttpRequest) -> HttpResponse:
    """List recurring invoices, running ones first.

    Args:
        request: The current request.

    Returns:
        The list page.
    """
    order = {"active": 0, "paused": 1, "ended": 2}
    rows = sorted(_schedules(request).prefetch_related("lines"), key=lambda r: order[r.status])
    monthly = sum((r.subtotal / r.every_months for r in rows if r.is_active), start=ZERO)
    context = {
        "schedules": rows,
        "monthly": money(monthly),
        "due": len(services.due(request.company)),  # type: ignore[attr-defined]
    }
    return shell(request, "recurring/list.html", context, "recurring")


def _edit(request: HttpRequest, schedule: RecurringInvoice | None) -> HttpResponse:
    """Shared create/edit screen for a schedule and its lines.

    Args:
        request: GET or POST; ``start`` in the POST also starts it.
        schedule: The schedule to edit, or None to create one.

    Returns:
        The form, or a redirect to the schedule after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    initial = {}
    if schedule is None and request.GET.get("contact", "").isdigit():
        initial["contact"] = request.GET["contact"]
    form = RecurringInvoiceForm(
        request.POST or None, instance=schedule, company=company, initial=initial
    )
    formset = RecurringLineFormSet(
        request.POST or None,
        instance=schedule or RecurringInvoice(),
        form_kwargs={"company": company},
    )
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            doc = form.save(commit=False)
            if schedule is None:
                doc.company = company
                doc.account_id = company.account_id
            doc.save()
            formset.instance = doc
            formset.save()
        if "start" in request.POST:
            return _start(request, doc)
        messages.success(request, f"{doc} saved.")
        return redirect("recurring:detail", pk=doc.pk)
    customers = form.fields["contact"].queryset  # type: ignore[attr-defined]
    context = {
        "form": form,
        "formset": formset,
        "schedule": schedule,
        "contact_rates": contact_rate_map(company, customers, "sales"),
        "item_data": sales_picker_data(company),
    }
    return shell(request, "recurring/form.html", context, "recurring")


@company_view("recurring")
def create(request: HttpRequest) -> HttpResponse:
    """Set up a new recurring invoice.

    Args:
        request: GET (``?contact=<id>`` preselects the customer) or POST.

    Returns:
        The form, or a redirect to the new schedule.
    """
    return _edit(request, None)


@company_view("recurring")
def edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change a recurring invoice; invoices already made stay as they are.

    Args:
        request: GET or POST.
        pk: Schedule id.

    Returns:
        The form, or a redirect after saving.
    """
    return _edit(request, get_object_or_404(_schedules(request), pk=pk))


@company_view("recurring")
def detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show a schedule with its coming dates and the invoices it made.

    Args:
        request: The current request.
        pk: Schedule id.

    Returns:
        The detail page.
    """
    schedule = get_object_or_404(_schedules(request), pk=pk)
    lines = list(schedule.lines.select_related("tax_rate"))
    vat_rows = vat_breakdown(lines)
    subtotal = sum((r.base for r in vat_rows), ZERO)
    context = {
        "schedule": schedule,
        "lines": lines,
        "vat_rows": vat_rows,
        "subtotal": subtotal,
        "total": subtotal + sum((r.vat for r in vat_rows), ZERO),
        "upcoming": [(date, schedule.period_label(date)) for date in schedule.upcoming()],
        "runs": schedule.runs.select_related("invoice__contact")[:50],
    }
    return shell(request, "recurring/detail.html", context, "recurring")


def _start(request: HttpRequest, schedule: RecurringInvoice) -> HttpResponse:
    """Start a schedule, make what is due today, and report the outcome.

    Args:
        request: The current request.
        schedule: The schedule.

    Returns:
        A redirect to the schedule.
    """
    try:
        schedule = services.start(schedule)
    except services.RecurringError as exc:
        messages.error(request, str(exc))
        return redirect("recurring:detail", pk=schedule.pk)
    made = services.run_one(schedule, user=request.user)  # type: ignore[arg-type]
    if made:
        messages.success(request, f"{schedule} is active and today's invoice is made.")
    else:
        messages.success(
            request, f"{schedule} is active. Next invoice on {schedule.next_date:%d-%m-%Y}."
        )
    return redirect("recurring:detail", pk=schedule.pk)


@company_view("recurring")
@require_POST
def start(request: HttpRequest, pk: int) -> HttpResponse:
    """Start or resume a schedule.

    Args:
        request: POST.
        pk: Schedule id.

    Returns:
        A redirect to the schedule.
    """
    return _start(request, get_object_or_404(_schedules(request), pk=pk))


@company_view("recurring")
@require_POST
def pause(request: HttpRequest, pk: int) -> HttpResponse:
    """Pause a schedule.

    Args:
        request: POST.
        pk: Schedule id.

    Returns:
        A redirect to the schedule.
    """
    schedule = services.pause(get_object_or_404(_schedules(request), pk=pk))
    messages.success(request, f"{schedule} is paused. It makes no invoices until you start it.")
    return redirect("recurring:detail", pk=pk)


@company_view("recurring")
@require_POST
def run_due(request: HttpRequest) -> HttpResponse:
    """Make the company's due invoices now instead of waiting for the daily job.

    Args:
        request: POST.

    Returns:
        A redirect to the list.
    """
    company = request.company  # type: ignore[attr-defined]
    count = 0
    for schedule in services.due(company):
        count += len(services.run_one(schedule, user=request.user))  # type: ignore[arg-type]
    messages.success(
        request, f"{count} invoice{'s' if count != 1 else ''} made. Find them under Invoices."
    )
    return redirect("recurring:list")


@company_view("recurring")
@require_POST
def delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a schedule that never made an invoice.

    Args:
        request: POST.
        pk: Schedule id.

    Returns:
        A redirect to the list.
    """
    schedule = get_object_or_404(_schedules(request), pk=pk)
    if schedule.runs.exists():
        messages.error(request, "This one already made invoices, so it can only be paused.")
        return redirect("recurring:detail", pk=pk)
    schedule.delete()
    messages.success(request, "Recurring invoice deleted.")
    return redirect("recurring:list")


@company_view("recurring")
@require_POST
def from_quote(request: HttpRequest, pk: int) -> HttpResponse:
    """Set up a recurring invoice with the lines of an accepted quote.

    Args:
        request: POST.
        pk: Quote id.

    Returns:
        A redirect to the new schedule's edit screen, or back to the quote.
    """
    company = request.company  # type: ignore[attr-defined]
    quote = get_object_or_404(Quote, company=company, pk=pk)
    if quote.status != Quote.Status.ACCEPTED:
        messages.error(request, "Only an accepted quote can become a recurring invoice.")
        return redirect("quotes:detail", pk=pk)
    schedule = services.from_document(
        company, quote.contact, quote.title, quote.lines.all(), quote.reference
    )
    messages.info(request, "Check how often and from when, then click Save and start.")
    return redirect("recurring:edit", pk=schedule.pk)


@company_view("recurring")
@require_POST
def from_invoice(request: HttpRequest, pk: int) -> HttpResponse:
    """Set up a recurring invoice with the lines of an invoice.

    Args:
        request: POST.
        pk: Invoice id.

    Returns:
        A redirect to the new schedule's edit screen.
    """
    company = request.company  # type: ignore[attr-defined]
    invoice = get_object_or_404(Invoice, company=company, kind=Invoice.Kind.INVOICE, pk=pk)
    lines = list(invoice.lines.all())
    name = lines[0].description if lines else invoice.contact.name
    schedule = services.from_document(company, invoice.contact, name, lines, invoice.reference)
    messages.info(request, "Check how often and from when, then click Save and start.")
    return redirect("recurring:edit", pk=schedule.pk)
