"""Mileage log screens: trips of a year, vehicles, the allowance and the printed log."""

from __future__ import annotations

import contextlib
import datetime as dt
from decimal import Decimal
from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from ledgerax.assettax.models import Vehicle
from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import is_owner_business
from ledgerax.crm.models import Contact
from ledgerax.mileage import lookup, services
from ledgerax.mileage.forms import BookForm, CarForm, TripForm
from ledgerax.mileage.models import KM0, Car, MileageClaim, Trip
from ledgerax.mileage.rates import km_rate
from ledgerax.tenancy.models import Company
from ledgerax.web.access import company_view, shell

NAV = "mileage"
#: Years offered in the year picker, counted back from the current one.
YEARS_BACK = 4


def _address(row: Company | Contact) -> str:
    """The address of a company or contact on one line.

    Args:
        row: The company or contact.

    Returns:
        E.g. "Damrak 1, 1012LG Amsterdam"; empty without a street.
    """
    if not row.address_line:
        return ""
    town = f"{row.postal_code} {row.city}".strip()
    return f"{row.address_line}, {town}" if town else row.address_line


def _trip_context(company: Company, form: TripForm) -> dict[str, Any]:
    """What the trip form needs besides its fields.

    Args:
        company: The company.
        form: The trip form.

    Returns:
        Known addresses for the pickers, the customers' addresses, and which
        vehicles need odometer readings.
    """
    contacts = {
        c.pk: a
        for c in Contact.objects.filter(company=company, is_active=True)
        if (a := _address(c))
    }
    recent = Trip.objects.filter(company=company).exclude(kind=Trip.Kind.PRIVATE)[:200]
    known = [_address(company), *(a for t in recent for a in (t.from_address, t.to_address))]
    known = list(dict.fromkeys(a for a in [*known, *contacts.values()] if a))
    return {
        "form": form,
        "known_addresses": known[:100],
        "contact_addresses": contacts,
        "cars_with_odometer": {
            c.pk: services.last_reading(c)
            for c in Car.objects.filter(company=company, ownership=Car.Ownership.BUSINESS)
        },
        "lookup_on": lookup.enabled(),
    }


def _initial_trip(request: HttpRequest, company: Company, year: int, car: Car | None) -> dict:
    """Starting values of the form for a new trip.

    ``?repeat=<trip>`` copies an earlier trip; ``?gap=<start>-<end>`` starts a
    private trip that fills a hole in the log.

    Args:
        request: GET.
        company: The company.
        year: Year on screen.
        car: Vehicle picked in the filter, if any.

    Returns:
        Initial form data.
    """
    today = dt.date.today()
    initial: dict[str, Any] = {
        "date": today if year == today.year else dt.date(year, 12, 31),
        "car": car or Car.objects.filter(company=company, used_until__isnull=True).first(),
        "from_address": _address(company),
    }
    repeat = request.GET.get("repeat", "")
    if repeat.isdigit():
        old = Trip.objects.filter(company=company, pk=repeat).first()
        if old:
            for name in ("car", "kind", "contact", "from_address", "to_address", "purpose"):
                initial[name] = getattr(old, name)
            initial["distance_km"] = old.work_km or old.distance_km
    start, _, end = request.GET.get("gap", "").partition("-")
    if car and start.isdigit() and end.isdigit():
        initial.update(
            kind=Trip.Kind.PRIVATE,
            start_odometer=int(start),
            end_odometer=int(end),
            from_address="",
        )
        with contextlib.suppress(ValueError):
            initial["date"] = dt.date.fromisoformat(request.GET.get("on", ""))
    return initial


@company_view(NAV)
def log(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """The trips of a year, with a form to log one and the allowance to book.

    Args:
        request: GET with an optional ``car``, or POST with a trip.
        year: Calendar year (this year when left out).

    Returns:
        The page, or a redirect after logging.
    """
    company = request.company  # type: ignore[attr-defined]
    now = dt.date.today().year
    year = year or now
    cars = list(Car.objects.filter(company=company).select_related("driver"))
    picked = request.GET.get("car", "")
    car = next((c for c in cars if str(c.pk) == picked), None)
    form = (
        TripForm(request.POST, company=company)
        if request.method == "POST"
        else TripForm(company=company, initial=_initial_trip(request, company, year, car))
    )
    if request.method == "POST" and form.is_valid():
        saved = form.save_trips()
        km = sum((t.distance_km for t in saved), KM0)
        messages.success(
            request, f"{'Trip' if len(saved) == 1 else 'Two trips'} logged: {km.normalize():f} km."
        )
        url = reverse("mileage:log_year", args=[saved[0].date.year])
        return redirect(f"{url}?car={car.pk}" if car else url)
    trips = Trip.objects.filter(company=company, date__year=year).select_related("car", "contact")
    if car:
        trips = trips.filter(car=car)
    rows = list(trips)
    rate, known = km_rate(year)
    open_claims = services.claimable(company, year)
    context = {
        **_trip_context(company, form),
        "year": year,
        "years": sorted({*range(now, now - YEARS_BACK, -1), year}, reverse=True),
        "cars": cars,
        "car": car,
        "car_qs": f"car={car.pk}" if car else "",
        "trips": rows,
        "business_km": sum((t.work_km for t in rows if t.kind == Trip.Kind.BUSINESS), KM0),
        "commute_km": sum((t.work_km for t in rows if t.kind == Trip.Kind.COMMUTE), KM0),
        "private_km": sum((t.private_km for t in rows), KM0),
        "rate": rate,
        "rate_known": known,
        "open_claims": open_claims,
        "open_amount": sum((c.amount for c in open_claims), Decimal("0.00")),
        "claims": MileageClaim.objects.filter(company=company, year=year).select_related(
            "entry", "driver"
        ),
        "book_until": min(dt.date.today(), dt.date(year, 12, 31)),
        "logs": services.business_logs(company, year),
        "is_owner_business": is_owner_business(company),
        "payroll_km": request.tenant.sees_payroll  # type: ignore[attr-defined]
        and company.employees.filter(travel_km__gt=0).exists(),
    }
    return shell(request, "mileage/log.html", context, NAV)


@company_view(NAV)
def trip_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change a trip; POST ``delete`` removes it. A booked trip is locked.

    Args:
        request: GET or POST.
        pk: Trip id.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    trip = get_object_or_404(Trip.objects.select_related("claim__entry"), pk=pk, company=company)
    back = reverse("mileage:log_year", args=[trip.date.year])
    form = TripForm(request.POST or None, instance=trip, company=company)
    if request.method == "POST":
        if trip.is_locked:
            messages.error(request, "This trip is in a booked allowance. Undo the booking first.")
            return redirect("mileage:trip", pk)
        if "delete" in request.POST:
            trip.delete()
            messages.success(request, "Trip removed.")
            return redirect(back)
        if form.is_valid():
            form.save_trips()
            messages.success(request, "Trip saved.")
            return redirect("mileage:log_year", trip.date.year)
    context = {**_trip_context(company, form), "trip": trip, "back": back}
    return shell(request, "mileage/trip.html", context, NAV)


@company_view(NAV)
def car_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Add or change a vehicle; POST ``delete`` removes one without trips.

    Args:
        request: GET (``?vehicle=<id>`` copies one from the road tax register) or POST.
        pk: Vehicle id when editing.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    car = (
        get_object_or_404(Car, pk=pk, company=company)
        if pk
        else Car(account_id=company.account_id, company=company, driver=request.user)  # type: ignore[misc]
    )
    registered = request.GET.get("vehicle", "")
    if not pk and registered.isdigit():
        vehicle = get_object_or_404(Vehicle, pk=registered, company=company)
        car.ownership, car.plate = Car.Ownership.BUSINESS, vehicle.plate
        car.description = vehicle.description
        car.kind = vehicle.kind if vehicle.kind in Car.Kind.values else Car.Kind.OTHER
    form = CarForm(request.POST or None, instance=car, company=company)
    if request.method == "POST":
        if "delete" in request.POST and pk:
            if car.trips.exists():  # type: ignore[attr-defined]
                messages.error(request, "This vehicle has trips. Enter a last day instead.")
                return redirect("mileage:car", pk)
            car.delete()
            messages.success(request, "Vehicle removed.")
            return redirect("mileage:log")
        if form.is_valid():
            form.save()
            messages.success(request, f"{car} saved.")
            return redirect("mileage:log")
    return shell(request, "mileage/car_form.html", {"form": form, "car": car}, NAV)


@company_view(NAV)
def car_print(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """A vehicle's log of one year on A4, to keep as proof.

    Args:
        request: GET.
        pk: Vehicle id.
        year: Calendar year.

    Returns:
        The page without the app shell.
    """
    company = request.company  # type: ignore[attr-defined]
    car = get_object_or_404(Car, pk=pk, company=company)
    rate, _ = km_rate(year)
    data = services.car_log(car, year)
    context = {
        "company": company,
        "car": car,
        "year": year,
        "log": data,
        "rate": rate,
        "allowance": services.money((data.business + data.commute) * rate),
        "today": dt.date.today(),
    }
    return render(request, "mileage/print.html", context)


# --- Allowance ------------------------------------------------------------------------


@company_view(NAV)
@require_POST
def book(request: HttpRequest, year: int) -> HttpResponse:
    """Book one driver's allowance up to a date.

    Args:
        request: POST with ``until`` and ``driver``.
        year: Calendar year of the trips.

    Returns:
        A redirect to the log.
    """
    form = BookForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Pick the date up to which to book.")
        return redirect("mileage:log_year", year)
    try:
        claim = services.book_claim(
            request.company,  # type: ignore[attr-defined]
            form.cleaned_data["driver"],
            year,
            form.cleaned_data["until"],
            request.user,  # type: ignore[arg-type]
        )
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{claim} booked in {claim.entry.number}.")
    return redirect("mileage:log_year", year)


@company_view(NAV)
@require_POST
def undo(request: HttpRequest, pk: int) -> HttpResponse:
    """Reverse a booked allowance.

    Args:
        request: POST.
        pk: Allowance id.

    Returns:
        A redirect to the log.
    """
    claim = get_object_or_404(MileageClaim, pk=pk, company=request.company)  # type: ignore[attr-defined]
    year = claim.year
    try:
        services.undo_claim(claim, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "The allowance was reversed; its trips can be changed again.")
    return redirect("mileage:log_year", year)


# --- Help while filling in the form -------------------------------------------------------


@company_view(NAV)
@require_GET
def addresses(request: HttpRequest) -> JsonResponse:
    """Addresses that match what is typed.

    Args:
        request: GET with ``q``.

    Returns:
        ``{"addresses": [...]}``.
    """
    found = lookup.search(request.GET.get("q", ""))
    return JsonResponse({"addresses": [p.label for p in found]})


@company_view(NAV)
@require_GET
def here(request: HttpRequest) -> JsonResponse:
    """The address at the phone's or computer's position.

    Args:
        request: GET with ``lat`` and ``lon``.

    Returns:
        ``{"address": "..."}``, empty when nothing is found.
    """
    try:
        lat, lon = float(request.GET["lat"]), float(request.GET["lon"])
    except (KeyError, ValueError):
        return JsonResponse({"address": ""}, status=400)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return JsonResponse({"address": ""}, status=400)
    return JsonResponse({"address": lookup.address_at(lat, lon)})


@company_view(NAV)
@require_GET
def distance(request: HttpRequest) -> HttpResponse:
    """A suggestion for the distance between two addresses.

    Args:
        request: GET with ``from`` and ``to``.

    Returns:
        A small HTML fragment: last time's distance, else an estimate, plus a route link.
    """
    start = request.GET.get("from", "").strip()[:200]
    end = request.GET.get("to", "").strip()[:200]
    if not start or not end or start.lower() == end.lower():
        return HttpResponse("")
    known = services.known_distance(request.company, start, end)  # type: ignore[attr-defined]
    context = {
        "known": known,
        "estimate": None if known else lookup.estimate_km(start, end),
        "route": lookup.route_link(start, end),
    }
    return render(request, "mileage/_distance.html", context)
