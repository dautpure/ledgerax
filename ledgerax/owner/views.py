"""Screens for the owner of an eenmanszaak or VOF: income tax, hours, private account, BV move."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ledgerax.books.models import FiscalYear
from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import year_bounds
from ledgerax.owner import conversion as conv_service
from ledgerax.owner import private as private_service
from ledgerax.owner.forms import (
    ConversionForm,
    HoursEntryForm,
    IncomeTaxForm,
    MovementForm,
    PrivateUseForm,
    company_people,
)
from ledgerax.owner.hours import progress
from ledgerax.owner.income_tax import calculate, estimate_for
from ledgerax.owner.models import BvConversion, HoursEntry, IncomeTaxYear
from ledgerax.readiness.services import before_move
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company
from ledgerax.web.access import company_view, may_write_in, shell

#: Years offered in the year pickers, counted back from the current one.
YEARS_BACK = 4


def _years(selected: int) -> list[int]:
    """Years for the year picker, newest first.

    Args:
        selected: The year on screen.

    Returns:
        The current year and a few before it, plus the selected one.
    """
    now = dt.date.today().year
    return sorted({*range(now, now - YEARS_BACK, -1), selected}, reverse=True)


def _closed(company: Company, year: int) -> bool:
    """Tell whether a financial year is closed.

    Args:
        company: The business.
        year: Financial year.

    Returns:
        True when closed.
    """
    return FiscalYear.objects.filter(company=company, year=year, status="closed").exists()


# --- Income tax ----------------------------------------------------------------


@company_view("income-tax")
def income_tax(request: HttpRequest) -> HttpResponse:
    """Open this year's income tax estimate.

    Args:
        request: GET.

    Returns:
        A redirect to the current year.
    """
    return redirect("owner:income_tax_year", dt.date.today().year)


@company_view("income-tax")
def income_tax_year(request: HttpRequest, year: int) -> HttpResponse:
    """The owner's income tax estimate for one year.

    Args:
        request: GET, or POST with the inputs.
        year: Calendar year.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        inputs = estimate_for(company, year)
    form = IncomeTaxForm(request.POST or None, instance=inputs, company=company)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Income tax inputs for {year} saved.")
        return redirect("owner:income_tax_year", year)
    context = {
        "year": year,
        "years": _years(year),
        "inputs": inputs,
        "calc": calculate(inputs),
        "form": form,
        "is_vof": company.legal_form == Company.LegalForm.VOF,
    }
    return shell(request, "owner/income_tax.html", context, "income-tax")


# --- Hours criterion -------------------------------------------------------------


def _hours_person(request: HttpRequest, year: int) -> tuple[int, IncomeTaxYear | None]:
    """Whose hours to show: ``?user=``, else the year's entrepreneur, else the signed-in user.

    Args:
        request: The request.
        year: Calendar year.

    Returns:
        ``(user id, the year's income tax inputs if any)``.
    """
    company = request.company  # type: ignore[attr-defined]
    inputs = IncomeTaxYear.objects.filter(company=company, year=year).first()
    people = {u.pk for u in company_people(company)}
    wanted = request.GET.get("user", "")
    if wanted.isdigit() and int(wanted) in people:
        return int(wanted), inputs
    if inputs and inputs.owner_id:
        return inputs.owner_id, inputs
    return int(request.user.pk or 0), inputs


@company_view("hours")
def hours(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """Progress towards the 1,225 hours, with the own log of non-client hours.

    Args:
        request: GET, or POST with a new log entry.
        year: Calendar year (this year when left out).

    Returns:
        The page, or a redirect after logging.
    """
    company = request.company  # type: ignore[attr-defined]
    year = year or dt.date.today().year
    user_id, inputs = _hours_person(request, year)
    entry = HoursEntry(account_id=company.account_id, company=company, user_id=user_id)
    default_day = dt.date.today() if dt.date.today().year == year else dt.date(year, 12, 31)
    form = HoursEntryForm(request.POST or None, instance=entry, initial={"date": default_day})
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{entry.hours} h logged on {entry.date:%d-%m-%Y}.")
        return redirect(f"{request.path}?user={user_id}")
    context = {
        "year": year,
        "years": _years(year),
        "progress": progress(
            company,
            user_id,
            year,
            job_hours=inputs.job_hours if inputs else 0,  # type: ignore[arg-type]
            starter=bool(inputs and inputs.starter),
        ),
        "entries": HoursEntry.objects.filter(company=company, user_id=user_id, date__year=year)[
            :50
        ],
        "people": company_people(company),
        "person_id": user_id,
        "person_qs": f"user={user_id}",
        "form": form,
    }
    return shell(request, "owner/hours.html", context, "hours")


@company_view("hours")
def hours_print(request: HttpRequest, year: int) -> HttpResponse:
    """A printable overview of the year's hours, to keep as proof.

    Args:
        request: GET.
        year: Calendar year.

    Returns:
        The A4 page without the app shell.
    """
    from ledgerax.timesheets.models import TimeEntry

    company = request.company  # type: ignore[attr-defined]
    user_id, inputs = _hours_person(request, year)
    context = {
        "company": company,
        "year": year,
        "person": company_people(company).filter(pk=user_id).first(),
        "progress": progress(
            company,
            user_id,
            year,
            job_hours=inputs.job_hours if inputs else 0,  # type: ignore[arg-type]
            starter=bool(inputs and inputs.starter),
        ),
        "own": HoursEntry.objects.filter(
            company=company, user_id=user_id, date__year=year
        ).order_by("date", "id"),
        "client": TimeEntry.objects.filter(company=company, user_id=user_id, date__year=year)
        .select_related("contact")
        .order_by("date", "id"),
        "today": dt.date.today(),
    }
    return render(request, "owner/hours_print.html", context)


@company_view("hours")
@require_POST
def hours_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove an entry from the own hours log.

    Args:
        request: POST.
        pk: Entry id.

    Returns:
        A redirect to the hours of that year.
    """
    entry = get_object_or_404(HoursEntry, pk=pk, company=request.company)  # type: ignore[attr-defined]
    year, user_id = entry.date.year, entry.user_id
    entry.delete()
    messages.success(request, "Entry removed.")
    return redirect(f"/hours/{year}/?user={user_id}")


# --- Private account -------------------------------------------------------------


@company_view("private")
def private(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """Private withdrawals and deposits of a year, with a form to record one.

    Args:
        request: GET, or POST with a movement.
        year: Financial year (this year when left out).

    Returns:
        The page, or a redirect after booking.
    """
    from ledgerax.owner.income_tax import private_totals

    company = request.company  # type: ignore[attr-defined]
    year = year or dt.date.today().year
    start, end = year_bounds(company, year)
    form = MovementForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            entry = private_service.record_movement(
                company,
                user=request.user,  # type: ignore[arg-type]
                **form.cleaned_data,
            )
        except PostingError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Booked in {entry.number}.")
            return redirect("owner:private_year", entry.date.year)
    withdrawals, deposits = private_totals(company, start, end)
    use = company.private_uses.filter(year=year).first()
    context = {
        "year": year,
        "years": _years(year),
        "lines": private_service.private_lines(company, start, end),
        "withdrawals": withdrawals,
        "deposits": deposits,
        "net": withdrawals - deposits,
        "use": use,
        "form": form,
        "closed": _closed(company, year),
    }
    return shell(request, "owner/private.html", context, "private")


@company_view("private")
def private_use(request: HttpRequest, year: int) -> HttpResponse:
    """Private use of the car and phone in a year, and its booking.

    Args:
        request: GET, or POST with the inputs.
        year: Calendar year.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        row = private_service.private_use_for(company, year)
    form = PrivateUseForm(request.POST or None, instance=row)
    if request.method == "POST":
        if row.entry_id:
            messages.error(request, "Undo the booking before you change the figures.")
            return redirect("owner:private_use", year)
        if form.is_valid():
            form.save()
            messages.success(request, f"Private use {year} saved.")
            return redirect("owner:private_use", year)
    context = {
        "year": year,
        "years": _years(year),
        "row": row,
        "calc": private_service.calculate_private_use(row),
        "form": form,
        "closed": _closed(company, year),
        "end": year_bounds(company, year)[1],
    }
    return shell(request, "owner/private_use.html", context, "private")


@company_view("private")
@require_POST
def private_use_book(request: HttpRequest, year: int) -> HttpResponse:
    """Book the year's private use correction.

    Args:
        request: POST.
        year: Calendar year.

    Returns:
        A redirect to the page.
    """
    row = private_service.private_use_for(request.company, year)  # type: ignore[attr-defined]
    try:
        entry = private_service.book_private_use(row, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Private use {year} booked in {entry.number}.")
    return redirect("owner:private_use", year)


@company_view("private")
@require_POST
def private_use_log(request: HttpRequest, year: int) -> HttpResponse:
    """Take over from the trip log whether the car was driven over 500 km privately.

    Args:
        request: POST.
        year: Calendar year.

    Returns:
        A redirect to the page.
    """
    row = private_service.private_use_for(request.company, year)  # type: ignore[attr-defined]
    log = private_service.calculate_private_use(row).log
    if row.entry_id:
        messages.error(request, "Undo the booking before you change the figures.")
    elif log is None:
        messages.error(request, "There is no trip log of one business vehicle for this year.")
    else:
        row.car_over_500_km = not log.proves_no_addition
        row.save(update_fields=["car_over_500_km"])
        messages.success(request, "Private use updated from the trip log.")
    return redirect("owner:private_use", year)


@company_view("private")
@require_POST
def private_use_undo(request: HttpRequest, year: int) -> HttpResponse:
    """Reverse the booked private use correction.

    Args:
        request: POST.
        year: Calendar year.

    Returns:
        A redirect to the page.
    """
    row = private_service.private_use_for(request.company, year)  # type: ignore[attr-defined]
    try:
        private_service.undo_private_use(row, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"The private use of {year} was reversed.")
    return redirect("owner:private_use", year)


# --- Move to a BV ----------------------------------------------------------------


def _targets(request: HttpRequest) -> object:
    """BVs in the account that the user may book in.

    Args:
        request: The request.

    Returns:
        A queryset of companies.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    ids = [c.pk for c in tenant.companies if c.legal_form in conv_service.BV_FORMS]
    return Company.objects.filter(pk__in=ids).order_by("name")


@company_view("bv-conversion")
def conversion(request: HttpRequest) -> HttpResponse:
    """Plan the move into a BV: dates, checklist, opening balance.

    Args:
        request: GET, or POST with the plan.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    conv = BvConversion.objects.filter(company=company).first() or BvConversion(
        account_id=company.account_id,
        company=company,
        conversion_date=dt.date(dt.date.today().year + 1, 1, 1),
    )
    form = ConversionForm(
        request.POST or None, instance=conv, company=company, targets=_targets(request)
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "The plan to move into a BV is saved.")
        return redirect("owner:conversion")
    rows = conv_service.opening_balance(conv) if conv.conversion_date else []
    net = conv_service.net_assets(rows)
    context = {
        "readiness": before_move(company, conv.conversion_date) if conv.conversion_date else None,
        "conv": conv,
        "form": form,
        "steps": conv_service.steps(conv) if conv.conversion_date else [],
        "rows": rows,
        "net": net,
        "premium": net - conv.share_capital,
        "later": conv_service.later_entries(conv) if conv.pk else 0,
        "today": dt.date.today(),
    }
    return shell(request, "owner/conversion.html", context, "bv-conversion")


def _require_both(request: HttpRequest, conv: BvConversion) -> None:
    """Refuse the booking unless the user may write in the BV too.

    Args:
        request: The request.
        conv: The move.

    Raises:
        PermissionDenied: If the user can't book in the BV.
    """
    if conv.target_id and not may_write_in(request, conv.target_id):
        raise PermissionDenied("You need write access to the BV to carry the balance over.")


@company_view("bv-conversion")
@require_POST
def conversion_carry(request: HttpRequest) -> HttpResponse:
    """Carry the balance sheet over into the BV.

    Args:
        request: POST.

    Returns:
        A redirect to the plan.
    """
    conv = get_object_or_404(BvConversion, company=request.company)  # type: ignore[attr-defined]
    _require_both(request, conv)
    try:
        entry = conv_service.carry_over(conv, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Opening balance booked in {conv.target} as {entry.number}.")
    return redirect("owner:conversion")


@company_view("bv-conversion")
@require_POST
def conversion_undo(request: HttpRequest) -> HttpResponse:
    """Reverse the carried-over balance in both companies.

    Args:
        request: POST.

    Returns:
        A redirect to the plan.
    """
    conv = get_object_or_404(BvConversion, company=request.company)  # type: ignore[attr-defined]
    _require_both(request, conv)
    try:
        conv_service.undo_carry_over(conv, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "The opening balance was reversed in both companies.")
    return redirect("owner:conversion")
