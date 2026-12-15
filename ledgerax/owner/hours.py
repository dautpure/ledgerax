"""The hours criterion (urencriterium) tracker.

An entrepreneur gets the self-employed and starter's deductions only after
spending at least 1,225 hours on the business in the calendar year. With a
job next to it, more than half of the working time must go to the business
too (starters only need the 1,225 hours). The Belastingdienst may ask for
proof, so the hours must be recorded as you go.

Hours come from two places: the timesheets (client work, billable or not)
and the owner's own log of other business work (:class:`~ledgerax.owner.models.HoursEntry`):
administration, acquisition, travel, training.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce, ExtractMonth

from ledgerax.owner.models import HoursEntry
from ledgerax.owner.rates import rates_for
from ledgerax.tenancy.models import Company
from ledgerax.timesheets.models import TimeEntry

H0 = Decimal("0.00")


@dataclass(frozen=True)
class MonthHours:
    """Hours of one month.

    Attributes:
        month: First day of the month.
        client: Hours on the timesheets.
        other: Hours in the own log.
    """

    month: dt.date
    client: Decimal
    other: Decimal

    @property
    def total(self) -> Decimal:
        """Hours in the month."""
        return self.client + self.other


@dataclass
class HoursProgress:
    """Progress towards the hours criterion in one year.

    Attributes:
        year: Calendar year.
        target: Hours needed (1,225).
        months: Hours per month, January to December.
        by_activity: Own-log hours per activity label.
        today: Reference date for the pace.
        job_hours: Hours in a job in the year (for the more-than-half test).
        starter: Starters need only the 1,225 hours.
    """

    year: int
    target: Decimal
    months: list[MonthHours]
    by_activity: list[tuple[str, Decimal]] = field(default_factory=list)
    today: dt.date = field(default_factory=dt.date.today)
    job_hours: Decimal = H0
    starter: bool = False

    @property
    def client(self) -> Decimal:
        """Timesheet hours in the year."""
        return sum((m.client for m in self.months), H0)

    @property
    def other(self) -> Decimal:
        """Own-log hours in the year."""
        return sum((m.other for m in self.months), H0)

    @property
    def total(self) -> Decimal:
        """All business hours in the year."""
        return self.client + self.other

    @property
    def percent(self) -> int:
        """Progress towards the target, 0 to 100."""
        return min(int(self.total * 100 / self.target), 100) if self.target else 100

    @property
    def remaining(self) -> Decimal:
        """Hours still needed."""
        return max(self.target - self.total, H0)

    @property
    def year_fraction(self) -> Decimal:
        """Share of the year that has passed on the reference date (0 to 1)."""
        start, end = dt.date(self.year, 1, 1), dt.date(self.year, 12, 31)
        if self.today < start:
            return Decimal(0)
        if self.today >= end:
            return Decimal(1)
        return Decimal((self.today - start).days + 1) / Decimal((end - start).days + 1)

    @property
    def expected(self) -> Decimal:
        """Hours you'd have by now at an even pace to the target."""
        return (self.target * self.year_fraction).quantize(Decimal(1))

    @property
    def behind(self) -> bool:
        """True during the year when the hours are below an even pace."""
        return self.year_fraction < 1 and self.total < self.expected

    @property
    def weeks_left(self) -> int:
        """Whole weeks left in the year after the reference date."""
        end = dt.date(self.year, 12, 31)
        if self.today >= end:
            return 0
        start = max(self.today, dt.date(self.year, 1, 1))
        return max((end - start).days // 7, 1)

    @property
    def per_week_needed(self) -> Decimal:
        """Hours a week still needed to reach the target by 31 December."""
        if not self.remaining or not self.weeks_left:
            return H0
        return (self.remaining / self.weeks_left).quantize(Decimal("0.1"))

    @property
    def more_than_half(self) -> bool:
        """True when the business takes more than half of all working hours."""
        return self.total > self.job_hours

    @property
    def met(self) -> bool:
        """True when the hours criterion is met for the year so far."""
        return self.total >= self.target and (self.starter or self.more_than_half)


def progress(
    company: Company,
    user_id: int | None,
    year: int,
    *,
    today: dt.date | None = None,
    job_hours: Decimal = H0,
    starter: bool = False,
) -> HoursProgress:
    """Add up one person's business hours in a year.

    Args:
        company: The business.
        user_id: The entrepreneur; ``None`` counts every timesheet entry of
            the company (a one-person business) and every own-log entry.
        year: Calendar year.
        today: Reference date for the pace (defaults to today).
        job_hours: Hours worked in a job in the same year.
        starter: Whether the owner is a starter.

    Returns:
        The progress.
    """
    rates, _ = rates_for(year)
    ts = TimeEntry.objects.filter(company=company, date__year=year)
    own = HoursEntry.objects.filter(company=company, date__year=year)
    if user_id is not None:
        ts, own = ts.filter(user_id=user_id), own.filter(user_id=user_id)

    def per_month(qs: object) -> dict[int, Decimal]:
        """Sum hours per month number.

        Args:
            qs: A queryset of time or hours entries.

        Returns:
            ``{month: hours}``.
        """
        rows = (
            qs.annotate(m=ExtractMonth("date"))  # type: ignore[attr-defined]
            .values("m")
            .annotate(h=Coalesce(Sum("hours"), H0))
        )
        return {r["m"]: r["h"] for r in rows}

    client, other = per_month(ts), per_month(own)
    months = [
        MonthHours(dt.date(year, m, 1), client.get(m, H0), other.get(m, H0)) for m in range(1, 13)
    ]
    labels = dict(HoursEntry.Activity.choices)
    by_activity = [
        (labels.get(r["activity"], r["activity"]), r["h"])
        for r in own.values("activity").annotate(h=Coalesce(Sum("hours"), H0)).order_by("-h")
    ]
    return HoursProgress(
        year=year,
        target=rates.hours,
        months=months,
        by_activity=by_activity,
        today=today or dt.date.today(),
        job_hours=job_hours,
        starter=starter,
    )
