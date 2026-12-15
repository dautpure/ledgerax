"""Depreciation and the small-investment deduction from the fixed asset register.

Depreciation is straight-line per month: the month of purchase counts in
full, the month of disposal does not. What is written off never exceeds cost
minus residual value. Amounts are worked out cumulatively (written off by
the end of a year minus written off by the end of the year before), so
rounding never leaves a cent behind over the life of an asset.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.year_end import year_bounds
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.fixedassets.kia import MINIMUM_PER_ASSET, table_for
from ledgerax.fixedassets.models import DepreciationRun, FixedAsset
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Highest yearly depreciation the tax law allows for most assets (20% of cost).
TAX_MAX_RATE = Decimal("0.20")


def _month_index(day: dt.date) -> int:
    """Number a month, so the difference of two indexes counts months.

    Args:
        day: Any date in the month.

    Returns:
        ``year * 12 + month``.
    """
    return day.year * 12 + day.month


def written_off(asset: FixedAsset, until: dt.date) -> Decimal:
    """Depreciation from purchase up to and including a date's month.

    Args:
        asset: The asset.
        until: Last day counted.

    Returns:
        The cumulative depreciation, never more than cost minus residual value.
    """
    last = until
    if asset.disposed_on and asset.disposed_on <= until:
        # The month of disposal is not depreciated.
        last = asset.disposed_on.replace(day=1) - dt.timedelta(days=1)
    months = _month_index(last) - _month_index(asset.purchase_date) + 1
    if months <= 0:
        return ZERO
    total_months = asset.useful_life_years * 12
    if months >= total_months:
        return asset.depreciable
    return money(asset.depreciable * months / total_months)


def book_value(asset: FixedAsset, on: dt.date) -> Decimal:
    """Value on the balance sheet at the end of a day (zero once disposed of).

    Args:
        asset: The asset.
        on: The date.

    Returns:
        Cost minus depreciation so far.
    """
    if asset.purchase_date > on:
        return ZERO
    if asset.disposed_on and asset.disposed_on <= on:
        return ZERO
    return asset.cost - written_off(asset, on)


@dataclass(frozen=True)
class ScheduleRow:
    """One asset's figures for a financial year.

    Attributes:
        asset: The asset.
        opening: Book value at the start of the year.
        bought: Cost if bought in the year, else zero.
        depreciation: Depreciation of the year.
        closing: Book value at the end of the year (before a disposal).
        above_tax_max: True when the yearly rate is above the 20% tax limit.
    """

    asset: FixedAsset
    opening: Decimal
    bought: Decimal
    depreciation: Decimal
    closing: Decimal
    above_tax_max: bool


@dataclass
class Schedule:
    """The depreciation schedule of one financial year.

    Attributes:
        company: The company.
        year: Financial year.
        start: First day.
        end: Last day.
        rows: One row per asset that is on the books in the year.
        run: The booked depreciation, if any.
    """

    company: Company
    year: int
    start: dt.date
    end: dt.date
    rows: list[ScheduleRow] = field(default_factory=list)
    run: DepreciationRun | None = None

    @property
    def depreciation(self) -> Decimal:
        """Total depreciation of the year."""
        return sum((r.depreciation for r in self.rows), ZERO)

    @property
    def closing(self) -> Decimal:
        """Total book value at the year end."""
        return sum((r.closing for r in self.rows), ZERO)

    @property
    def booked_differs(self) -> bool:
        """True when what was booked no longer matches the register."""
        return self.run is not None and self.run.amount != self.depreciation


def schedule(company: Company, year: int) -> Schedule:
    """Work out each asset's depreciation in a financial year.

    Args:
        company: The company.
        year: Financial year (start year).

    Returns:
        The schedule, with the booked run if there is one.
    """
    start, end = year_bounds(company, year)
    before = start - dt.timedelta(days=1)
    sched = Schedule(company, year, start, end)
    sched.run = DepreciationRun.objects.filter(company=company, year=year).first()
    assets = FixedAsset.objects.filter(company=company, purchase_date__lte=end).exclude(
        disposed_on__lt=start
    )
    for a in assets.select_related("ledger_account"):
        dep = written_off(a, end) - written_off(a, before)
        bought = a.cost if a.purchase_date >= start else ZERO
        opening = a.cost - written_off(a, before) if a.purchase_date < start else ZERO
        sched.rows.append(
            ScheduleRow(
                asset=a,
                opening=opening,
                bought=bought,
                depreciation=dep,
                closing=opening + bought - dep,
                above_tax_max=a.yearly_rate > TAX_MAX_RATE,
            )
        )
    return sched


@dataclass
class Kia:
    """The small-investment deduction of one year.

    Attributes:
        year: Year of the investments.
        assets: Qualifying assets bought in the year.
        invested: Their total cost.
        deduction: The KIA.
        known: False when the year's amounts are not in Ledgerax yet.
    """

    year: int
    assets: list[FixedAsset]
    invested: Decimal
    deduction: Decimal
    known: bool


def kia(company: Company, year: int) -> Kia:
    """Add up the qualifying investments of a financial year and the KIA on them.

    Args:
        company: The company.
        year: Financial year (start year).

    Returns:
        The deduction with the assets it is based on.
    """
    start, end = year_bounds(company, year)
    assets = list(
        FixedAsset.objects.filter(
            company=company,
            kia_eligible=True,
            purchase_date__gte=start,
            purchase_date__lte=end,
            cost__gte=MINIMUM_PER_ASSET,
        )
    )
    invested = sum((a.cost for a in assets), ZERO)
    table, known = table_for(year)
    return Kia(year, assets, invested, table.deduction(invested), known)


def book_depreciation(company: Company, year: int, user: User | None = None) -> DepreciationRun:
    """Book a year's depreciation in one entry on the last day of the year.

    Args:
        company: The company.
        year: Financial year.
        user: Who books it.

    Returns:
        The run.

    Raises:
        PostingError: If it was booked already, there is nothing to book, or
            the year is closed.
    """
    sched = schedule(company, year)
    if sched.run:
        raise PostingError("The depreciation of this year is booked. Undo it to book it again.")
    per_account: dict[int, Decimal] = {}
    for r in sched.rows:
        if r.depreciation:
            key = r.asset.ledger_account_id
            per_account[key] = per_account.get(key, ZERO) + r.depreciation
    total = sum(per_account.values(), ZERO)
    if total <= 0:
        raise PostingError("There is no depreciation to book in this year.")
    accounts = LedgerAccount.objects.in_bulk(list(per_account))
    lines = [Line(account=system_account(company, "depreciation"), debit=total)]
    lines += [
        Line(account=accounts[pk], credit=amount, description="Depreciation")
        for pk, amount in sorted(per_account.items(), key=lambda kv: accounts[kv[0]].code)
    ]
    with transaction.atomic():
        entry = post_entry(
            company,
            sched.end,
            f"Depreciation FY{year}",
            lines,
            source=JournalEntry.Source.DEPRECIATION,
            reference=f"DEPR{year}",
            user=user,
        )
        run = DepreciationRun.objects.create(
            account_id=company.account_id,
            company=company,
            year=year,
            entry=entry,
            amount=total,
            booked_by=user,
        )
        audit.record("depreciation.book", obj=run, summary=f"Booked {run}: {total}")
    return run


def undo_depreciation(run: DepreciationRun, user: User | None = None) -> None:
    """Reverse a booked depreciation so the register can change and be booked again.

    Args:
        run: The booked run.
        user: Who undoes it.

    Raises:
        PostingError: If the year is closed.
    """
    with transaction.atomic():
        entry = run.entry
        label = str(run)
        run.delete()
        reverse_entry(entry, user=user, description=f"Undo {label}")
        audit.record("depreciation.undo", summary=f"Undid {label} of {entry.company}")
