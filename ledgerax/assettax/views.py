"""Screens for the property register (OZB) and the vehicle register (MRB)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.assettax import services
from ledgerax.assettax.forms import AssessmentForm, PropertyForm, VehicleForm
from ledgerax.assettax.models import Property, PropertyAssessment, Vehicle
from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import add_months
from ledgerax.compliance.calendar import sync_calendar
from ledgerax.compliance.models import ComplianceTask
from ledgerax.web.access import company_view, shell

NAV = "property-vehicles"


def _resync(request: HttpRequest) -> None:
    """Bring the compliance calendar in line after a register change.

    Args:
        request: The request (``request.company`` set).
    """
    sync_calendar(request.company)  # type: ignore[attr-defined]


@company_view(NAV)
def index(request: HttpRequest) -> HttpResponse:
    """Both registers, with the latest assessment and the next road tax period.

    Args:
        request: GET.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    props = list(Property.objects.filter(company=company).prefetch_related("assessments"))
    for p in props:
        p.latest = p.assessments.first()  # type: ignore[attr-defined]
    vehicles = list(Vehicle.objects.filter(company=company))
    for v in vehicles:
        v.next_period = services.next_period(v, today)  # type: ignore[attr-defined]
    tasks = ComplianceTask.objects.filter(
        company=company,
        kind__in=[ComplianceTask.Kind.OZB, ComplianceTask.Kind.MRB],
        status=ComplianceTask.Status.OPEN,
    ).order_by("due_date")[:6]
    context = {
        "properties": props,
        "vehicles": vehicles,
        "tasks": tasks,
        "today": today,
        "yearly_road_tax": sum(
            (v.quarterly_amount * 4 for v in vehicles if v.pays_road_tax and not v.disposed_on),
            start=Decimal(0),
        ),
    }
    return shell(request, "assettax/index.html", context, NAV)


# --- Properties ---------------------------------------------------------------


def _property(request: HttpRequest, pk: int) -> Property:
    """A property of the active company, or 404.

    Args:
        request: The request.
        pk: Property id.

    Returns:
        The property.
    """
    return get_object_or_404(Property, pk=pk, company=request.company)  # type: ignore[attr-defined]


@company_view(NAV)
def property_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """A property with its yearly assessments and proof files.

    Args:
        request: GET.
        pk: Property id.

    Returns:
        The page.
    """
    prop = _property(request, pk)
    assessments = list(prop.assessments.select_related("bill"))
    this_year = dt.date.today().year
    missing = [
        y
        for y in (this_year, this_year - 1)
        if prop.held_on_1_january(y) and not any(a.year == y for a in assessments)
    ]
    context = {"prop": prop, "assessments": assessments, "missing": missing}
    return shell(request, "assettax/property.html", context, NAV)


@company_view(NAV)
def property_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Add or change a property; POST ``delete`` removes one.

    Args:
        request: GET or POST.
        pk: Property id when editing.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    prop = (
        _property(request, pk) if pk else Property(account_id=company.account_id, company=company)
    )
    form = PropertyForm(request.POST or None, instance=prop, company=company)
    if request.method == "POST":
        if "delete" in request.POST and prop.pk:
            if prop.assessments.filter(bill__isnull=False).exists():
                messages.error(
                    request, "Assessments of this property are booked. Enter a sale date instead."
                )
                return redirect("assettax:property", prop.pk)
            name = prop.name
            prop.delete()
            _resync(request)
            messages.success(request, f"{name} removed from the register.")
            return redirect("assettax:index")
        if form.is_valid():
            form.save()
            _resync(request)
            messages.success(request, f"{prop.name} saved.")
            return redirect("assettax:property", prop.pk)
    return shell(request, "assettax/property_form.html", {"form": form, "prop": prop}, NAV)


@company_view(NAV)
def assessment_form(request: HttpRequest, pk: int) -> HttpResponse:
    """Enter a new yearly assessment for a property.

    Args:
        request: GET or POST.
        pk: Property id.

    Returns:
        The form, or a redirect after saving.
    """
    prop = _property(request, pk)
    year = request.GET.get("year", "")
    initial_year = int(year) if year.isdigit() else dt.date.today().year
    last = prop.assessments.first()
    row = PropertyAssessment(
        account_id=prop.account_id,
        estate=prop,
        year=initial_year,
        assessment_date=dt.date(initial_year, 2, 28),
        woz_value=last.woz_value if last else 0,
    )
    return _assessment_page(request, prop, row)


@company_view(NAV)
def assessment_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change an assessment; POST ``delete`` removes it while it has no approved bill.

    Args:
        request: GET or POST.
        pk: Assessment id.

    Returns:
        The form, or a redirect after saving.
    """
    row = get_object_or_404(
        PropertyAssessment.objects.select_related("estate", "bill"),
        pk=pk,
        estate__company=request.company,  # type: ignore[attr-defined]
    )
    return _assessment_page(request, row.estate, row)


def _assessment_page(request: HttpRequest, prop: Property, row: PropertyAssessment) -> HttpResponse:
    """Render or save the assessment form (shared by the two views above).

    Once the bill is approved only the objection can be changed, so the
    figures keep matching the books.

    Args:
        request: GET or POST.
        prop: The property.
        row: The assessment (unsaved when new).

    Returns:
        The page, or a redirect after saving.
    """
    locked = bool(row.bill and not row.bill.is_draft)
    form = AssessmentForm(request.POST or None, instance=row, prop=prop)
    if locked:
        for name, field in form.fields.items():
            field.disabled = name != "objection_filed"
    if request.method == "POST":
        if "delete" in request.POST and row.pk:
            if locked:
                messages.error(request, "The bill for this assessment is approved.")
                return redirect("assettax:assessment", row.pk)
            if row.bill:
                row.bill.delete()
            row.delete()
            _resync(request)
            messages.success(request, f"Assessment {row.year} removed.")
            return redirect("assettax:property", prop.pk)
        if form.is_valid():
            form.save()
            _resync(request)
            messages.success(request, f"{row} saved.")
            return redirect("assettax:assessment", row.pk)
    context = {"form": form, "prop": prop, "row": row, "locked": locked}
    return shell(request, "assettax/assessment.html", context, NAV)


@company_view(NAV)
@require_POST
def assessment_book(request: HttpRequest, pk: int) -> HttpResponse:
    """Prepare the draft bill for an assessment and open it.

    Args:
        request: POST.
        pk: Assessment id.

    Returns:
        A redirect to the new bill, or back with an error.
    """
    row = get_object_or_404(
        PropertyAssessment.objects.select_related("estate__company"),
        pk=pk,
        estate__company=request.company,  # type: ignore[attr-defined]
    )
    try:
        bill = services.book_assessment(row, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("assettax:assessment", row.pk)
    _resync(request)
    messages.success(request, "Draft bill ready. Check it, attach the assessment and approve it.")
    return redirect("purchases:bill_detail", bill.pk)


# --- Vehicles -----------------------------------------------------------------


def _vehicle(request: HttpRequest, pk: int) -> Vehicle:
    """A vehicle of the active company, or 404.

    Args:
        request: The request.
        pk: Vehicle id.

    Returns:
        The vehicle.
    """
    return get_object_or_404(Vehicle, pk=pk, company=request.company)  # type: ignore[attr-defined]


@company_view(NAV)
def vehicle_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """A vehicle with its road tax periods of the past year and the next six months.

    Args:
        request: GET.
        pk: Vehicle id.

    Returns:
        The page.
    """
    vehicle = _vehicle(request, pk)
    today = dt.date.today()
    bills = services.road_tax_bills(vehicle)
    periods = [
        {
            "start": start,
            "end": end,
            "due": start + dt.timedelta(days=services.MRB_PAYMENT_DAYS),
            "bill": bills.get(services.road_tax_reference(vehicle, start)),
            "current": start <= today <= end,
        }
        for start, end in vehicle.periods(add_months(today, -12), add_months(today, 6))
    ]
    periods.reverse()
    context = {
        "vehicle": vehicle,
        "periods": periods,
        "today": today,
        "mileage_car": vehicle.mileage_cars.first(),  # type: ignore[attr-defined]
    }
    return shell(request, "assettax/vehicle.html", context, NAV)


@company_view(NAV)
def vehicle_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Add or change a vehicle; POST ``delete`` removes one.

    Args:
        request: GET or POST.
        pk: Vehicle id when editing.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    vehicle = (
        _vehicle(request, pk)
        if pk
        else Vehicle(account_id=company.account_id, company=company, periods_start=dt.date.today())
    )
    form = VehicleForm(request.POST or None, instance=vehicle, company=company)
    if request.method == "POST":
        if "delete" in request.POST and vehicle.pk:
            if services.road_tax_bills(vehicle):
                messages.error(
                    request, "Road tax for this vehicle is booked. Enter a sale date instead."
                )
                return redirect("assettax:vehicle", vehicle.pk)
            plate = vehicle.plate
            vehicle.delete()
            _resync(request)
            messages.success(request, f"{plate} removed from the register.")
            return redirect("assettax:index")
        if form.is_valid():
            form.save()
            _resync(request)
            messages.success(request, f"{vehicle.plate} saved.")
            return redirect("assettax:vehicle", vehicle.pk)
    return shell(request, "assettax/vehicle_form.html", {"form": form, "vehicle": vehicle}, NAV)


@company_view(NAV)
@require_POST
def vehicle_book(request: HttpRequest, pk: int) -> HttpResponse:
    """Prepare the draft bill for one road tax period and open it.

    Args:
        request: POST with ``start`` (ISO date of the period start).
        pk: Vehicle id.

    Returns:
        A redirect to the new bill, or back with an error.
    """
    vehicle = _vehicle(request, pk)
    try:
        start = dt.date.fromisoformat(request.POST.get("start", ""))
        bill = services.book_road_tax(vehicle, start, request.user)  # type: ignore[arg-type]
    except ValueError:
        messages.error(request, "Pick a period to book.")
        return redirect("assettax:vehicle", vehicle.pk)
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("assettax:vehicle", vehicle.pk)
    _resync(request)
    messages.success(request, "Draft bill ready. Check it and approve it.")
    return redirect("purchases:bill_detail", bill.pk)
