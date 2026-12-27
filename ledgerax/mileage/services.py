"""Check the log of a business vehicle and book the allowance for private ones.

**Private vehicle.** Business kilometres, commuting included, times the
amount per kilometre are a cost of the business (4220). The driver paid the
car, so an eenmanszaak or VOF books it as a private deposit and a BV owes it
to the director's current account. There is no VAT on the allowance.

**Business vehicle.** With at most 500 private kilometres a year there is no
private-use addition (bijtelling), but only a complete log proves it: the
readings must follow on from each other. Kilometres between two trips that
nobody logged are therefore counted as private. For a vehicle used part of
the year the private kilometres are scaled up to a full year. For VAT,
commuting counts as private.
"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q, QuerySet

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.year_end import is_owner_business
from ledgerax.core import audit
from ledgerax.core.money import money
from ledgerax.mileage.models import KM0, Car, MileageClaim, Trip
from ledgerax.mileage.rates import PRIVATE_KM_LIMIT, km_rate
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User


# --- Log of a vehicle ---------------------------------------------------------------


@dataclass(frozen=True)
class Gap:
    """Kilometres on the odometer that are not in the log.

    Attributes:
        start: Reading where the log stops.
        end: Reading where it goes on.
        after: Date of the trip before the gap (or the first day in use).
        before: Date of the trip after it.
    """

    start: int
    end: int
    after: dt.date
    before: dt.date

    @property
    def km(self) -> int:
        """Missing kilometres."""
        return self.end - self.start


@dataclass
class CarLog:
    """One vehicle's log over a calendar year.

    Attributes:
        car: The vehicle.
        year: Calendar year.
        trips: Trips in driving order.
        gaps: Kilometres missing between trips.
        problems: Readings that contradict each other, in words.
    """

    car: Car
    year: int
    trips: list[Trip]
    gaps: list[Gap] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def _sum(self, kind: str) -> Decimal:
        """Non-private kilometres of one kind of trip.

        Args:
            kind: A :class:`~ledgerax.mileage.models.Trip.Kind` value.

        Returns:
            The kilometres, private detours left out.
        """
        return sum((t.work_km for t in self.trips if t.kind == kind), KM0)

    @property
    def business(self) -> Decimal:
        """Business kilometres without commuting."""
        return self._sum(Trip.Kind.BUSINESS)

    @property
    def commute(self) -> Decimal:
        """Commuting kilometres."""
        return self._sum(Trip.Kind.COMMUTE)

    @property
    def private(self) -> Decimal:
        """Logged private kilometres, detours included."""
        return sum((t.private_km for t in self.trips), KM0)

    @property
    def missing(self) -> int:
        """Kilometres in the gaps."""
        return sum(g.km for g in self.gaps)

    @property
    def total(self) -> Decimal:
        """All kilometres driven, gaps included."""
        return sum((t.distance_km for t in self.trips), KM0) + self.missing

    @property
    def complete(self) -> bool:
        """True when the readings follow on from each other without gaps."""
        return bool(self.trips) and not self.gaps and not self.problems

    @property
    def days_in_use(self) -> int:
        """Days of the year the vehicle was in use."""
        first = max(self.car.used_from, dt.date(self.year, 1, 1))
        last = min(self.car.used_until or dt.date.max, dt.date(self.year, 12, 31))
        return max((last - first).days + 1, 0)

    @property
    def full_year(self) -> bool:
        """True when the vehicle was in use the whole year."""
        return self.days_in_use == 365 + calendar.isleap(self.year)

    @property
    def yearly_private(self) -> Decimal:
        """Private kilometres, gaps included, scaled up to a full year."""
        km = self.private + self.missing
        if self.full_year or not self.days_in_use:
            return km
        days = 365 + calendar.isleap(self.year)
        return (km * days / self.days_in_use).quantize(Decimal("0.1"))

    @property
    def within_limit(self) -> bool:
        """True when at most 500 private kilometres a year were driven."""
        return self.yearly_private <= PRIVATE_KM_LIMIT

    @property
    def proves_no_addition(self) -> bool:
        """True when the log is complete and stays within 500 private kilometres."""
        return self.complete and self.within_limit

    @property
    def vat_private_share(self) -> Decimal:
        """Share of the kilometres that is private for VAT: commuting counts too."""
        if not self.total:
            return Decimal(0)
        return (self.private + self.missing + self.commute) / self.total

    @property
    def vat_private_percent(self) -> Decimal:
        """:attr:`vat_private_share` as a percentage with one decimal."""
        return (self.vat_private_share * 100).quantize(Decimal("0.1"))


def last_reading(car: Car, before: dt.date | None = None) -> int | None:
    """The latest odometer reading in the log.

    Args:
        car: The vehicle.
        before: Only look at trips before this date.

    Returns:
        The end reading of the latest trip, else the reading on the first
        day in use, else None.
    """
    trips = car.trips.filter(end_odometer__isnull=False)
    if before:
        trips = trips.filter(date__lt=before)
    last = trips.order_by("-end_odometer").values_list("end_odometer", flat=True).first()
    return last if last is not None else car.start_odometer


def car_log(car: Car, year: int) -> CarLog:
    """Read a vehicle's trips of a year and check that they follow on from each other.

    Only a business vehicle is checked; the readings of a private one are optional.

    Args:
        car: The vehicle.
        year: Calendar year.

    Returns:
        The log with its gaps and problems.
    """
    trips = list(
        car.trips.filter(date__year=year)
        .select_related("contact", "driver")
        .order_by("start_odometer" if car.is_business else "date", "date", "id")
    )
    log = CarLog(car=car, year=year, trips=trips)
    if not car.is_business or not trips:
        return log
    reading = last_reading(car, before=dt.date(year, 1, 1)) or 0
    day = max(car.used_from, dt.date(year, 1, 1))
    for t in trips:
        if t.start_odometer is None or t.end_odometer is None:
            log.problems.append(f"The trip on {t.date:%d-%m-%Y} has no odometer readings.")
            continue
        if t.start_odometer > reading:
            log.gaps.append(Gap(reading, t.start_odometer, day, t.date))
        elif t.start_odometer < reading:
            log.problems.append(
                f"The trip on {t.date:%d-%m-%Y} starts at {t.start_odometer} km, "
                f"but the log was already at {reading} km."
            )
        if t.date < day:
            log.problems.append(
                f"The trip on {t.date:%d-%m-%Y} has a higher reading than one on {day:%d-%m-%Y}."
            )
        reading, day = max(reading, t.end_odometer), max(day, t.date)
    return log


def business_logs(company: Company, year: int) -> list[CarLog]:
    """The logs of the company's business vehicles that have trips in a year.

    Args:
        company: The company.
        year: Calendar year.

    Returns:
        One log per vehicle.
    """
    cars = Car.objects.filter(
        company=company, ownership=Car.Ownership.BUSINESS, trips__date__year=year
    ).distinct()
    return [car_log(c, year) for c in cars]


# --- Distances ----------------------------------------------------------------------


def known_distance(company: Company, start: str, end: str) -> Decimal | None:
    """The distance driven last time between two addresses, in either direction.

    Args:
        company: The company.
        start: From address.
        end: To address.

    Returns:
        The kilometres without a private detour, or None for a new route.
    """
    trip = (
        Trip.objects.filter(company=company)
        .exclude(kind=Trip.Kind.PRIVATE)
        .filter(route_note="")
        .filter(
            Q(from_address__iexact=start, to_address__iexact=end)
            | Q(from_address__iexact=end, to_address__iexact=start)
        )
        .order_by("-date", "-id")
        .first()
    )
    return trip.work_km if trip and trip.work_km else None


# --- Allowance ------------------------------------------------------------------------


@dataclass(frozen=True)
class Claimable:
    """Trips of one driver whose allowance is not booked yet.

    Attributes:
        driver: Who drove.
        trips: How many trips.
        km: Business kilometres.
        rate: Amount per kilometre.
        amount: Kilometres times the rate.
        last: Date of the latest trip.
    """

    driver: User | None
    trips: int
    km: Decimal
    rate: Decimal
    amount: Decimal
    last: dt.date


def _open_trips(company: Company, year: int) -> QuerySet[Trip]:
    """Trips with a private vehicle that can still be booked.

    Args:
        company: The company.
        year: Calendar year.

    Returns:
        A queryset.
    """
    return (
        Trip.objects.filter(
            company=company,
            car__ownership=Car.Ownership.PRIVATE,
            date__year=year,
            claim__isnull=True,
        )
        .exclude(kind=Trip.Kind.PRIVATE)
        .select_related("driver")
        .order_by("date", "id")
    )


def _total(driver: User | None, trips: Iterable[Trip], year: int) -> Claimable:
    """Add up trips into an allowance.

    Args:
        driver: Who drove.
        trips: Their trips, at least one, oldest first.
        year: Calendar year.

    Returns:
        The totals.
    """
    trips = list(trips)
    km = sum((t.work_km for t in trips), KM0)
    rate, _ = km_rate(year)
    return Claimable(driver, len(trips), km, rate, money(km * rate), trips[-1].date)


def claimable(company: Company, year: int) -> list[Claimable]:
    """The allowance still to book, per driver.

    Args:
        company: The company.
        year: Calendar year.

    Returns:
        One row per driver with open trips.
    """
    per_driver: dict[int | None, list[Trip]] = {}
    for t in _open_trips(company, year):
        per_driver.setdefault(t.driver_id, []).append(t)
    return [_total(trips[0].driver, trips, year) for trips in per_driver.values()]


def book_claim(
    company: Company,
    driver_id: int | None,
    year: int,
    until: dt.date,
    user: User | None = None,
) -> MileageClaim:
    """Book one driver's allowance for the open trips up to a date.

    Args:
        company: The company.
        driver_id: Who drove.
        year: Calendar year of the trips.
        until: Last day to include; the entry gets this date.
        user: Who books it.

    Returns:
        The booked allowance.

    Raises:
        PostingError: If there is nothing to book, the date is outside the
            year, or that financial year is closed.
    """
    if until.year != year:
        raise PostingError(f"Pick a date in {year}: the amount per km is set per year.")
    with transaction.atomic():
        open_trips = _open_trips(company, year).filter(driver_id=driver_id, date__lte=until)
        trips = list(open_trips.select_for_update(of=("self",)))
        if not trips:
            raise PostingError("There are no trips to book up to that date.")
        total = _total(trips[0].driver, trips, year)
        if total.amount <= 0:
            raise PostingError("These trips have no business kilometres.")
        owner = is_owner_business(company)
        text = f"Mileage allowance {total.km} km x {total.rate}"
        entry = post_entry(
            company,
            until,
            text,
            [
                Line(system_account(company, "km_allowance"), debit=total.amount),
                Line(
                    system_account(company, "private_deposits" if owner else "dga_current"),
                    credit=total.amount,
                ),
            ],
            source=JournalEntry.Source.OWNER if owner else JournalEntry.Source.EXPENSE,
            reference=f"KM{until:%Y%m%d}",
            user=user,
        )
        claim = MileageClaim.objects.create(
            account_id=company.account_id,
            company=company,
            driver_id=driver_id,
            year=year,
            until=until,
            km=total.km,
            rate=total.rate,
            amount=total.amount,
            entry=entry,
            booked_by=user,
        )
        Trip.objects.filter(pk__in=[t.pk for t in trips]).update(claim=claim)
        audit.record("mileage.book", obj=claim, summary=f"Booked {claim}: {claim.amount}")
    return claim


def undo_claim(claim: MileageClaim, user: User | None = None) -> None:
    """Reverse a booked allowance and unlock its trips.

    Args:
        claim: The allowance.
        user: Who undoes it.

    Raises:
        PostingError: If the financial year is closed.
    """
    with transaction.atomic():
        entry, text = claim.entry, str(claim)
        audit.record("mileage.undo", obj=claim, summary=f"Undid {text}: {claim.amount}")
        claim.trips.update(claim=None)
        claim.delete()
        reverse_entry(entry, user=user, description=f"Undo {text}")
