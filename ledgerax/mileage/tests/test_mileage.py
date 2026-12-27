"""Mileage log: trips, the check of a business vehicle, the allowance and private use."""

import datetime as dt
import io
import json
import urllib.error
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.assettax.models import Vehicle
from ledgerax.books.models import FiscalYear, JournalEntry
from ledgerax.books.posting import PostingError
from ledgerax.books.reports import balance
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.demo.factories import CompanyFactory, MembershipFactory
from ledgerax.mileage import lookup, services
from ledgerax.mileage.forms import CarForm, TripForm
from ledgerax.mileage.models import Car, MileageClaim, Trip
from ledgerax.mileage.rates import KM_RATES, km_rate
from ledgerax.owner.private import calculate_private_use, private_use_for
from ledgerax.tenancy.models import Company, Membership

D = Decimal
HOME = "Kerkstraat 1, 3581AA Utrecht"
CLIENT = "Coolsingel 40, 3011AD Rotterdam"


@pytest.fixture
def sole(two_tenants):
    """Alice's eenmanszaak in the Acme account."""
    company: Company = CompanyFactory(  # type: ignore[assignment]
        account=two_tenants["acme"],
        name="Alice Advies",
        legal_form=Company.LegalForm.EENMANSZAAK,
        vat_status=Company.VatStatus.CHARGES,
    )
    MembershipFactory(company=company, user=two_tenants["alice"], role=Membership.Role.OWNER)
    return company


@pytest.fixture
def own_car(sole, two_tenants):
    """Alice's private car."""
    return _car(sole, two_tenants["alice"], "Volvo V60", "AB-123-C")


@pytest.fixture
def work_car(sole, two_tenants):
    """A car on the books of the eenmanszaak, at 1,000 km on 1 January 2025."""
    return _car(
        sole,
        two_tenants["alice"],
        "Skoda Enyaq",
        "XY-987-Z",
        ownership="business",
        start_odometer=1000,
    )


def _car(company, driver, name, plate, **extra):
    extra.setdefault("used_from", dt.date(2025, 1, 1))
    return Car.objects.create(
        account_id=company.account_id,
        company=company,
        driver=driver,
        description=name,
        plate=plate,
        **extra,
    )


def _trip(car, day, km=None, *, start=None, kind="business", **extra):
    """Log a trip; with ``start`` the odometer runs from there over ``km``."""
    return Trip.objects.create(
        account_id=car.account_id,
        company=car.company,
        car=car,
        driver=car.driver,
        date=day,
        kind=kind,
        distance_km=D(km),
        start_odometer=start,
        end_odometer=start + km if start is not None else None,
        **{"from_address": HOME, "to_address": CLIENT, **extra},
    )


def _signed_in(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def _post(car, **extra):
    """Form data of a business trip."""
    return {
        "car": car.pk,
        "date": "2025-03-03",
        "kind": "business",
        "from_address": HOME,
        "to_address": CLIENT,
        "purpose": "Meeting",
        **extra,
    }


# --- Rates and models -------------------------------------------------------------


def test_rate_per_year():
    assert km_rate(2025) == (D("0.23"), True)
    assert km_rate(2026) == (D("0.25"), True)
    assert km_rate(2040) == (KM_RATES[max(KM_RATES)], False)
    assert km_rate(2001) == (D("0.23"), False)


def test_private_trip_is_fully_private_and_plate_links_the_register(sole, two_tenants):
    van = Vehicle.objects.create(
        account_id=sole.account_id, company=sole, plate="V-12-BB", periods_start=dt.date(2025, 1, 1)
    )
    car = _car(sole, two_tenants["alice"], "Van", "v 12 bb", ownership="business", start_odometer=0)
    assert car.plate == "V12BB" and car.vehicle == van
    trip = _trip(car, dt.date(2025, 2, 1), 30, start=0, kind="private")
    assert trip.private_km == 30 and trip.work_km == 0


def test_rows_stay_inside_the_account(own_car, two_tenants):
    _trip(own_car, dt.date(2025, 2, 1), 60)
    with tenant_context(two_tenants["beta"].pk):
        assert not Car.objects.exists() and not Trip.objects.exists()
    with tenant_context(two_tenants["acme"].pk):
        assert Car.objects.count() == 1 and Trip.objects.count() == 1


# --- Business vehicle check -----------------------------------------------------------


def test_complete_log_proves_500_km(work_car):
    _trip(work_car, dt.date(2025, 1, 10), 100, start=1000)
    _trip(work_car, dt.date(2025, 1, 11), 20, start=1100, kind="commute")
    _trip(work_car, dt.date(2025, 1, 12), 80, start=1120, kind="private")
    log = services.car_log(work_car, 2025)
    assert log.complete and log.full_year and log.proves_no_addition
    assert (log.business, log.commute, log.private, log.total) == (100, 20, 80, 200)
    assert log.vat_private_percent == D("50.0")  # commuting is private for VAT


def test_gaps_count_as_private(work_car):
    _trip(work_car, dt.date(2025, 1, 10), 100, start=1040)
    _trip(work_car, dt.date(2025, 3, 1), 100, start=1640)
    log = services.car_log(work_car, 2025)
    assert [(g.start, g.end, g.km) for g in log.gaps] == [(1000, 1040, 40), (1140, 1640, 500)]
    assert not log.complete and log.yearly_private == 540 and not log.within_limit


def test_next_year_goes_on_from_the_last_reading(work_car):
    _trip(work_car, dt.date(2025, 12, 30), 100, start=1000)
    _trip(work_car, dt.date(2026, 1, 5), 10, start=1100)
    assert services.car_log(work_car, 2026).complete


def test_contradicting_readings_are_reported(work_car):
    _trip(work_car, dt.date(2025, 5, 1), 100, start=1000)
    _trip(work_car, dt.date(2025, 4, 1), 100, start=1100)
    _trip(work_car, dt.date(2025, 6, 1), 100, start=1150)
    log = services.car_log(work_car, 2025)
    assert len(log.problems) == 2 and not log.complete


def test_part_of_a_year_is_scaled_up(sole, two_tenants):
    car = _car(
        sole,
        two_tenants["alice"],
        "Polo",
        "PP11PP",
        ownership="business",
        start_odometer=0,
        used_from=dt.date(2025, 8, 1),
    )
    _trip(car, dt.date(2025, 9, 1), 300, start=0, kind="private")
    log = services.car_log(car, 2025)
    assert log.days_in_use == 153 and log.yearly_private == D("715.7")
    assert log.complete and not log.proves_no_addition


# --- Allowance ---------------------------------------------------------------------------


def test_allowance_of_an_eenmanszaak_is_a_private_deposit(sole, own_car, two_tenants):
    alice = two_tenants["alice"]
    _trip(own_car, dt.date(2026, 1, 5), 61)
    _trip(own_car, dt.date(2026, 1, 6), D("12.5"), kind="commute")
    _trip(own_car, dt.date(2026, 1, 7), 20, private_km=D(5))
    _trip(own_car, dt.date(2026, 1, 8), 99, kind="private")
    later = _trip(own_car, dt.date(2026, 2, 5), 10)
    [row] = services.claimable(sole, 2026)
    assert (row.km, row.amount, row.trips) == (D("98.5"), D("24.63"), 4)
    claim = services.book_claim(sole, alice.pk, 2026, dt.date(2026, 1, 31), alice)
    assert (claim.km, claim.rate, claim.amount) == (D("88.5"), D("0.25"), D("22.13"))
    assert balance(sole, "km_allowance") == D("22.13")
    lines = {ln.ledger_account.system_key: ln for ln in claim.entry.lines.all()}
    assert lines["private_deposits"].credit == D("22.13")
    assert not any(ln.vat_code for ln in lines.values())
    later.refresh_from_db()
    assert not later.is_locked and [c.km for c in services.claimable(sole, 2026)] == [10]


def test_allowance_of_a_bv_is_owed_to_the_director(books):
    company = books["company"]
    car = _car(company, books["bob"], "Golf", "GG22GG")
    _trip(car, dt.date(2025, 6, 2), 100)
    claim = services.book_claim(company, books["bob"].pk, 2025, dt.date(2025, 6, 30))
    lines = {ln.ledger_account.system_key: ln for ln in claim.entry.lines.all()}
    assert lines["dga_current"].credit == D("23.00")
    assert claim.entry.source == JournalEntry.Source.EXPENSE


def test_undo_reverses_and_unlocks(sole, own_car, two_tenants):
    trip = _trip(own_car, dt.date(2026, 1, 5), 100)
    claim = services.book_claim(sole, two_tenants["alice"].pk, 2026, dt.date(2026, 1, 31))
    services.undo_claim(claim)
    trip.refresh_from_db()
    assert not trip.is_locked and not MileageClaim.objects.exists()
    assert balance(sole, "km_allowance") == 0


def test_booking_refuses_what_is_wrong(sole, own_car, two_tenants):
    alice = two_tenants["alice"].pk
    with pytest.raises(PostingError, match="no trips"):
        services.book_claim(sole, alice, 2025, dt.date(2025, 12, 31))
    _trip(own_car, dt.date(2025, 1, 5), 100)
    with pytest.raises(PostingError, match="Pick a date in 2025"):
        services.book_claim(sole, alice, 2025, dt.date(2026, 1, 31))
    FiscalYear.objects.create(
        account_id=sole.account_id,
        company=sole,
        year=2025,
        start=dt.date(2025, 1, 1),
        end=dt.date(2025, 12, 31),
        status=FiscalYear.Status.CLOSED,
    )
    with pytest.raises(PostingError, match="closed"):
        services.book_claim(sole, alice, 2025, dt.date(2025, 12, 31))
    assert Trip.objects.get().claim is None


def test_business_car_trips_are_never_paid_per_km(sole, work_car):
    _trip(work_car, dt.date(2025, 1, 10), 100, start=1000)
    assert services.claimable(sole, 2025) == []


# --- Private use of the business car -----------------------------------------------------


def test_private_use_follows_the_log(client, sole, work_car, two_tenants):
    _trip(work_car, dt.date(2025, 1, 10), 150, start=1000)
    _trip(work_car, dt.date(2025, 1, 11), 50, start=1150, kind="private")
    row = private_use_for(sole, 2025)
    row.car_list_price = D(40000)
    row.save()
    assert calculate_private_use(row).car_vat == D("1080.00")  # 2.7% of the list price
    c = _signed_in(client, two_tenants["alice"], sole)
    page = c.get(reverse("owner:private_use", args=[2025])).content.decode()
    assert "Use it: at most 500 km private" in page
    c.post(reverse("owner:private_use_log", args=[2025]))
    row.refresh_from_db()
    assert row.car_over_500_km is False
    calc = calculate_private_use(row)
    assert calc.car_addition_full == 0 and calc.car_vat == 0
    assert any("VAT is still due" in n for n in calc.notes)
    row.car_vat_by_log, row.car_vat_input = True, D("800.00")
    calc = calculate_private_use(row)
    assert calc.vat_from_log and calc.car_vat == D("200.00")  # 50 of 200 km
    assert not any("VAT is still due" in n for n in calc.notes)


def test_incomplete_log_keeps_the_flat_vat(sole, work_car):
    _trip(work_car, dt.date(2025, 1, 10), 150, start=1200)
    row = private_use_for(sole, 2025)
    row.car_list_price, row.car_vat_by_log, row.car_vat_input = D(40000), True, D(800)
    calc = calculate_private_use(row)
    assert not calc.vat_from_log and calc.car_vat == D("1080.00")
    assert any("complete log" in n for n in calc.notes)
    row.car_over_500_km = False
    assert any("does not prove" in n for n in calculate_private_use(row).notes)


# --- Forms --------------------------------------------------------------------------------


def test_return_trip_goes_on_from_the_last_reading(sole, work_car):
    _trip(work_car, dt.date(2025, 1, 10), 50, start=1000)
    form = TripForm(_post(work_car, distance_km="60", return_trip="on"), company=sole)
    assert form.is_valid(), form.errors
    there, back = form.save_trips()
    assert (there.start_odometer, there.end_odometer) == (1050, 1110)
    assert (back.start_odometer, back.end_odometer) == (1110, 1170)
    assert (back.from_address, back.to_address) == (CLIENT, HOME)
    assert there.driver == work_car.driver and services.car_log(work_car, 2025).complete


def test_return_trip_leaves_the_detour_out(sole, own_car):
    form = TripForm(
        _post(own_car, distance_km="70", private_km="10", return_trip="on"), company=sole
    )
    assert form.is_valid(), form.errors
    there, back = form.save_trips()
    assert (there.work_km, back.distance_km, back.private_km) == (60, 60, 0)


@pytest.mark.parametrize(
    ("extra", "field"),
    [
        ({"to_address": ""}, "to_address"),
        ({"purpose": ""}, "purpose"),
        ({"date": "2024-12-31"}, "date"),
        ({"date": "2999-01-01"}, "date"),
        ({"private_km": "61"}, "private_km"),
        ({"distance_km": ""}, "end_odometer"),
        ({"start_odometer": "1100", "end_odometer": "1090"}, "end_odometer"),
        ({"start_odometer": "900", "end_odometer": "950"}, "start_odometer"),
        ({"start_odometer": "1010", "end_odometer": "1060"}, "start_odometer"),
    ],
)
def test_wrong_trips_are_refused(sole, work_car, extra, field):
    _trip(work_car, dt.date(2025, 1, 10), 50, start=1000)
    form = TripForm(_post(work_car, **{"distance_km": "60", **extra}), company=sole)
    assert not form.is_valid() and field in form.errors


def test_private_car_needs_only_a_distance(sole, own_car):
    assert not TripForm(_post(own_car), company=sole).is_valid()
    form = TripForm(_post(own_car, distance_km="60.4"), company=sole)
    assert form.is_valid() and form.save_trips()[0].distance_km == D("60.4")


def test_private_trip_can_become_business(sole, own_car):
    trip = _trip(own_car, dt.date(2025, 3, 3), 60, kind="private")
    assert TripForm(instance=trip, company=sole)["private_km"].value() == 0
    form = TripForm(_post(own_car, distance_km="60", private_km="0"), instance=trip, company=sole)
    assert form.is_valid() and form.save_trips()[0].work_km == 60


def test_vehicle_form_rules(sole, work_car, two_tenants):
    base = {
        "ownership": "business",
        "kind": "car",
        "description": "Tesla",
        "driver": two_tenants["alice"].pk,
        "used_from": "2025-01-01",
    }
    form = CarForm({**base, "plate": "xy987z"}, instance=Car(company=sole), company=sole)
    assert set(form.errors) == {"plate", "start_odometer"}
    ok = CarForm({**base, "ownership": "private"}, instance=Car(company=sole), company=sole)
    assert ok.is_valid(), ok.errors
    _trip(work_car, dt.date(2025, 1, 10), 50, start=1000)
    changed = CarForm(
        {**base, "ownership": "private", "plate": "XY987Z", "start_odometer": 1000}
        | {"used_from": "2025-02-01"},
        instance=work_car,
        company=sole,
    )
    assert "used_from" in changed.errors
    assert changed.cleaned_data["ownership"] == "business"  # fixed once there are trips


# --- Screens ------------------------------------------------------------------------------


def test_log_book_and_lock_on_the_screens(client, sole, two_tenants):
    c = _signed_in(client, two_tenants["alice"], sole)
    assert "Add the vehicle you drive first" in c.get(reverse("mileage:log")).content.decode()
    c.post(
        reverse("mileage:car_create"),
        {
            "ownership": "private",
            "kind": "car",
            "description": "Volvo",
            "plate": "AB-123-C",
            "driver": two_tenants["alice"].pk,
            "used_from": "2025-01-01",
        },
    )
    car = Car.objects.get()
    url = reverse("mileage:log_year", args=[2025])
    resp = c.post(url, _post(car, distance_km="60", return_trip="on"), follow=True)
    page = resp.content.decode()
    assert "Two trips logged: 120 km." in page and "€ 27,60" in page
    trip = Trip.objects.all()[0]
    c.post(reverse("mileage:book", args=[2025]), {"until": "2025-12-31", "driver": car.driver_id})
    claim = MileageClaim.objects.get()
    assert claim.amount == D("27.60")
    edit = reverse("mileage:trip", args=[trip.pk])
    assert claim.entry.number in c.get(edit).content.decode()
    c.post(edit, {"delete": "1"})
    assert Trip.objects.count() == 2  # locked
    c.post(reverse("mileage:undo", args=[claim.pk]))
    c.post(edit, {"delete": "1"})
    assert Trip.objects.count() == 1
    assert AuditEvent.objects.filter(action="mileage.book").exists()


def test_errors_and_repeat_and_gap_fill_the_form(client, sole, work_car, two_tenants):
    c = _signed_in(client, two_tenants["alice"], sole)
    trip = _trip(work_car, dt.date(2025, 1, 10), 100, start=1040)
    url = reverse("mileage:log_year", args=[2025])
    page = c.get(url).content.decode()
    assert "40 km missing between 1.000 and 1.040 km" in page
    assert f"car={work_car.pk}&gap=1000-1040&on=2025-01-10" in page
    form = c.get(f"{url}?car={work_car.pk}&gap=1000-1040&on=2025-01-10").context["form"]
    assert form.initial["kind"] == "private" and form.initial["end_odometer"] == 1040
    form = c.get(f"{url}?repeat={trip.pk}").context["form"]
    assert form.initial["to_address"] == CLIENT and form.initial["distance_km"] == 100
    assert "Enter the odometer" in c.post(url, _post(work_car)).content.decode()


def test_print_shows_what_the_belastingdienst_asks(client, sole, work_car, two_tenants):
    _trip(work_car, dt.date(2025, 1, 10), 100, start=1000, route_note="Via A12")
    c = _signed_in(client, two_tenants["alice"], sole)
    page = c.get(reverse("mileage:print", args=[work_car.pk, 2025])).content.decode()
    for text in ("Skoda Enyaq", "XY987Z", "01-01-2025", "1.000", "1.100", HOME, CLIENT, "Via A12"):
        assert text in page
    assert "Complete" in page


def test_road_tax_vehicle_starts_a_log(client, sole, two_tenants):
    van = Vehicle.objects.create(
        account_id=sole.account_id,
        company=sole,
        plate="V12BB",
        description="Transporter",
        kind="van",
        periods_start=dt.date(2025, 1, 1),
    )
    c = _signed_in(client, two_tenants["alice"], sole)
    assert "Start a log" in c.get(reverse("assettax:vehicle", args=[van.pk])).content.decode()
    form = c.get(f"{reverse('mileage:car_create')}?vehicle={van.pk}").context["form"]
    assert form["plate"].value() == "V12BB" and form["ownership"].value() == "business"


def test_other_companies_and_readers_are_kept_out(client, sole, own_car, two_tenants):
    trip = _trip(own_car, dt.date(2025, 1, 5), 60)
    c = _signed_in(client, two_tenants["carol"], two_tenants["beta_co"])
    assert c.get(reverse("mileage:trip", args=[trip.pk])).status_code == 404
    assert c.get(reverse("mileage:car", args=[own_car.pk])).status_code == 404
    MembershipFactory(company=sole, user=two_tenants["bob"], role=Membership.Role.READ_ONLY)
    c = _signed_in(client, two_tenants["bob"], sole)
    url = reverse("mileage:log_year", args=[2025])
    assert "Log a trip" not in c.get(url).content.decode()
    assert c.post(url, _post(own_car, distance_km="5")).status_code == 403


# --- Address lookup ----------------------------------------------------------------------


@pytest.fixture
def pdok(settings, monkeypatch):
    """Switch the lookup on with canned answers; returns the URLs asked for."""
    from django.core.cache import cache

    cache.clear()
    settings.LEDGERAX_ADDRESS_LOOKUP = "pdok"
    asked = []

    def answer(url, timeout):
        asked.append(url)
        utrecht = "Utrecht" in url or "/reverse?" in url
        doc = {
            "weergavenaam": "Kerkstraat 1, 3581AA Utrecht" if utrecht else CLIENT,
            "centroide_ll": "POINT(5.12 52.09)" if utrecht else "POINT(4.48 51.92)",
            "woonplaatsnaam": "Utrecht" if utrecht else "Rotterdam",
            "postcode": "3581AA" if utrecht else "3011AD",
        }
        return io.BytesIO(json.dumps({"response": {"docs": [doc]}}).encode())

    monkeypatch.setattr("urllib.request.urlopen", answer)
    yield asked
    cache.clear()


def test_estimate_and_search(pdok):
    assert lookup.search("ab") == [] and not pdok
    assert lookup.search("Kerkstraat Utrecht")[0].label == HOME
    assert lookup.estimate_km(HOME, CLIENT) == 62  # 48 km in a straight line
    count = len(pdok)
    lookup.estimate_km(HOME, CLIENT)
    assert len(pdok) == count  # remembered
    assert lookup.address_at(52.09, 5.12) == HOME


def test_foreign_address_is_not_taken_for_a_dutch_one(pdok):
    assert lookup.locate("Messeallee 11, Essen") is None
    assert lookup.estimate_km(HOME, "Messeallee 11, Essen") is None


def test_town_may_have_its_everyday_name(monkeypatch):
    place = lookup.Place("Stationsplein 1, 2515BT 's-Gravenhage", 52.07, 4.32, "'s-Gravenhage")
    monkeypatch.setattr(lookup, "search", lambda text, rows=6: [place])
    assert lookup.locate("Stationsplein 1, Den Haag") == place
    assert lookup.locate("Stationsplein 1, Den Bosch") is None


def test_lookup_fails_quietly(settings, monkeypatch, pdok):
    def down(url, timeout):
        raise urllib.error.URLError("down")

    monkeypatch.setattr("urllib.request.urlopen", down)
    assert lookup.search("Damrak 1 Amsterdam") == [] and lookup.address_at(52.0, 5.0) == ""
    settings.LEDGERAX_ADDRESS_LOOKUP = "off"
    assert not lookup.enabled() and lookup.estimate_km(HOME, CLIENT) is None


def test_form_helpers(client, sole, own_car, two_tenants, pdok):
    c = _signed_in(client, two_tenants["alice"], sole)
    found = c.get(reverse("mileage:addresses"), {"q": "Kerkstraat Utrecht"}).json()
    assert found == {"addresses": [HOME]}
    assert c.get(reverse("mileage:here"), {"lat": "52.09", "lon": "5.12"}).json()["address"] == HOME
    assert c.get(reverse("mileage:here"), {"lat": "nan", "lon": "5"}).status_code == 400
    assert c.get(reverse("mileage:here")).status_code == 400
    url = reverse("mileage:distance")
    assert c.get(url, {"from": HOME, "to": HOME}).content == b""
    assert "About" in c.get(url, {"from": HOME, "to": CLIENT}).content.decode()
    _trip(own_car, dt.date(2025, 1, 5), 61)
    page = c.get(url, {"from": CLIENT, "to": HOME}).content.decode()
    assert "Last time" in page and 'data-use-km="61"' in page and "google.com/maps" in page
