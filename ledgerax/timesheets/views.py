"""Timesheet screens: a week of hours, unbilled time per customer, invoicing it."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal

from django.contrib import messages
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from ledgerax.crm.models import Contact
from ledgerax.timesheets.forms import TimeEntryForm
from ledgerax.timesheets.models import TimeEntry
from ledgerax.timesheets.services import NothingToInvoiceError, invoice_time, unbilled
from ledgerax.web.access import company_view, shell


def _entries(request: HttpRequest) -> QuerySet[TimeEntry]:
    """Time entries of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset with customer, user and invoice loaded.
    """
    return TimeEntry.objects.filter(company=request.company).select_related(  # type: ignore[attr-defined]
        "contact", "user", "invoice_line__invoice__vat_period"
    )


def _monday(value: str | None) -> dt.date:
    """Parse ``?week=`` into the Monday of that week (default: this week).

    Args:
        value: An ISO date, or None.

    Returns:
        The Monday on or before the date.
    """
    try:
        day = dt.date.fromisoformat(value) if value else dt.date.today()
    except ValueError:
        day = dt.date.today()
    return day - dt.timedelta(days=day.weekday())


def _week(day: dt.date) -> HttpResponse:
    """Redirect to the timesheet week containing a day.

    Args:
        day: Any date.

    Returns:
        The redirect.
    """
    return redirect(f"{reverse('timesheets:list')}?week={day.isoformat()}")


@company_view("timesheets")
def entry_list(request: HttpRequest) -> HttpResponse:
    """Show a week of time (or all unbilled time, or the time on one invoice).

    Args:
        request: GET with ``week``, ``unbilled=1`` or ``invoice=<id>``.

    Returns:
        The timesheet page with an add form and unbilled totals per customer.
    """
    company = request.company  # type: ignore[attr-defined]
    monday = _monday(request.GET.get("week"))
    mode = "week"
    qs = _entries(request)
    if request.GET.get("unbilled") == "1":
        mode = "unbilled"
        qs = qs.filter(billable=True, invoice_line__isnull=True)
    elif request.GET.get("invoice", "").isdigit():
        mode = "invoice"
        qs = qs.filter(invoice_line__invoice_id=request.GET["invoice"])
    else:
        qs = qs.filter(date__gte=monday, date__lt=monday + dt.timedelta(days=7))
    entries = list(qs.order_by("date", "id"))
    per_customer: dict[Contact, list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for e in unbilled(company):
        per_customer[e.contact][0] += e.hours
        per_customer[e.contact][1] += e.amount
    initial = {
        "date": dt.date.today()
        if mode != "week"
        else min(dt.date.today(), monday + dt.timedelta(days=6))
    }
    context = {
        "entries": entries,
        "mode": mode,
        "monday": monday,
        "sunday": monday + dt.timedelta(days=6),
        "prev_week": monday - dt.timedelta(days=7),
        "next_week": monday + dt.timedelta(days=7),
        "total_hours": sum((e.hours for e in entries), Decimal(0)),
        "total_amount": sum((e.amount for e in entries if e.billable), Decimal(0)),
        "unbilled": sorted(per_customer.items(), key=lambda kv: kv[0].name),
        "form": TimeEntryForm(company=company, initial=initial),
    }
    return shell(request, "timesheets/list.html", context, "timesheets")


@company_view("timesheets")
@require_POST
def create(request: HttpRequest) -> HttpResponse:
    """Record a time entry for the signed-in user.

    Args:
        request: POST with the time entry form.

    Returns:
        A redirect to the week of the entry, or the page with errors.
    """
    company = request.company  # type: ignore[attr-defined]
    form = TimeEntryForm(request.POST, company=company)
    if form.is_valid():
        entry = form.save(commit=False)
        entry.company = company
        entry.account_id = company.account_id
        entry.user = request.user
        entry.hourly_rate = form.cleaned_data["hourly_rate"]
        entry.save()
        messages.success(request, f"{entry.hours} h for {entry.contact} recorded.")
        return _week(entry.date)
    return shell(request, "timesheets/form.html", {"form": form, "entry": None}, "timesheets")


@company_view("timesheets")
def edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change a time entry that is not on a final invoice.

    Args:
        request: GET or POST.
        pk: Entry id.

    Returns:
        The form, or a redirect to the entry's week.
    """
    entry = get_object_or_404(_entries(request), pk=pk)
    if entry.is_locked:
        messages.info(request, "This time is on a final invoice and can't be changed.")
        return redirect("timesheets:list")
    form = TimeEntryForm(request.POST or None, instance=entry, company=request.company)  # type: ignore[attr-defined]
    if request.method == "POST" and form.is_valid():
        entry = form.save(commit=False)
        entry.hourly_rate = form.cleaned_data["hourly_rate"]
        entry.save()
        messages.success(request, "Time entry saved.")
        return _week(entry.date)
    return shell(request, "timesheets/form.html", {"form": form, "entry": entry}, "timesheets")


@company_view("timesheets")
@require_POST
def delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a time entry that is not on a final invoice.

    Args:
        request: POST.
        pk: Entry id.

    Returns:
        A redirect to the entry's week.
    """
    entry = get_object_or_404(_entries(request), pk=pk)
    if entry.is_locked:
        messages.error(request, "This time is on a final invoice and can't be deleted.")
    else:
        entry.delete()
        messages.success(request, "Time entry deleted.")
    return _week(entry.date)


@company_view("timesheets")
@require_POST
def invoice(request: HttpRequest) -> HttpResponse:
    """Turn a customer's unbilled time into a draft invoice.

    Args:
        request: POST with ``contact``.

    Returns:
        A redirect to the draft invoice.
    """
    company = request.company  # type: ignore[attr-defined]
    contact = get_object_or_404(
        Contact.objects.filter(company=company), pk=request.POST.get("contact")
    )
    try:
        draft = invoice_time(company, contact)
    except NothingToInvoiceError as exc:
        messages.error(request, str(exc))
        return redirect("timesheets:list")
    messages.success(
        request, f"Draft invoice for {contact} created from {draft.lines.count()} time entries."
    )
    return redirect("sales:detail", pk=draft.pk)
