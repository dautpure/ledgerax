"""Corporate income tax (vennootschapsbelasting, Vpb) estimate and provision.

The estimate starts from the commercial result before tax in the ledger,
takes off income from participations (the participation exemption,
deelnemingsvrijstelling), adds non-deductible costs and other corrections,
sets off earlier losses and applies the two rate brackets. In a fiscal unity
the parent's estimate adds up every member's result.

Rates (unchanged 2025-2026): 19% on the first EUR 200,000 of taxable profit,
25.8% above. A later year without known rates uses the latest known ones.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, JournalLine
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.year_end import net_result, year_bounds
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.corporate.models import FiscalUnity, VpbEstimate
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User


@dataclass(frozen=True)
class VpbRates:
    """The Vpb brackets of one year.

    Attributes:
        bracket: Upper limit of the low bracket.
        low: Rate in the low bracket, as a fraction.
        high: Rate above the bracket.
    """

    bracket: Decimal
    low: Decimal
    high: Decimal

    @property
    def low_percent(self) -> str:
        """The low rate as text, e.g. "19"."""
        return f"{(self.low * 100).normalize():f}"

    @property
    def high_percent(self) -> str:
        """The high rate as text, e.g. "25.8"."""
        return f"{(self.high * 100).normalize():f}"


#: Known rates per year.
RATES: dict[int, VpbRates] = {
    2023: VpbRates(Decimal(200000), Decimal("0.19"), Decimal("0.258")),
    2024: VpbRates(Decimal(200000), Decimal("0.19"), Decimal("0.258")),
    2025: VpbRates(Decimal(200000), Decimal("0.19"), Decimal("0.258")),
    2026: VpbRates(Decimal(200000), Decimal("0.19"), Decimal("0.258")),
}


def rates_for(year: int) -> tuple[VpbRates, bool]:
    """The rates of a year.

    Args:
        year: Financial year.

    Returns:
        ``(rates, known)``: ``known`` is False when the latest known rates
        stand in for a year whose rates aren't in :data:`RATES` yet.
    """
    if year in RATES:
        return RATES[year], True
    known = max((y for y in RATES if y <= year), default=min(RATES))
    return RATES[known], False


@dataclass
class MemberFigures:
    """The commercial figures of one company in the estimate.

    Attributes:
        company: The company.
        result_before_tax: Profit before Vpb (Vpb charge left out).
        participation_income: Dividends and gains from participations.
    """

    company: Company
    result_before_tax: Decimal
    participation_income: Decimal


@dataclass
class VpbCalculation:
    """The worked-out Vpb estimate.

    Attributes:
        estimate: The stored inputs.
        members: Figures per company (one row, or one per fiscal unity member).
        rates: Rates used.
        rates_known: False when the year's rates are not known yet.
        unity: The fiscal unity, when the company is its parent.
        parent_unity: The unity the company is a member of (it files nothing itself).
    """

    estimate: VpbEstimate
    members: list[MemberFigures]
    rates: VpbRates
    rates_known: bool
    unity: FiscalUnity | None = None
    parent_unity: FiscalUnity | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def result_before_tax(self) -> Decimal:
        """Commercial result before Vpb, all members together."""
        return sum((m.result_before_tax for m in self.members), ZERO)

    @property
    def participation_exemption(self) -> Decimal:
        """Participation income taken off (deelnemingsvrijstelling)."""
        return sum((m.participation_income for m in self.members), ZERO)

    @property
    def before_losses(self) -> Decimal:
        """Taxable profit before setting off earlier losses."""
        e = self.estimate
        return (
            self.result_before_tax
            - self.participation_exemption
            + e.non_deductible
            + e.other_adjustments
        )

    @property
    def taxable(self) -> Decimal:
        """Taxable amount (belastbaar bedrag), whole euros, never negative."""
        amount = self.before_losses - self.estimate.loss_offset
        return max(amount, ZERO).quantize(Decimal(1), rounding=ROUND_DOWN)

    @property
    def loss(self) -> Decimal:
        """Loss this year, to carry forward (zero when profitable)."""
        return max(-self.before_losses, ZERO)

    @property
    def tax_low(self) -> Decimal:
        """Tax in the low bracket."""
        return money(min(self.taxable, self.rates.bracket) * self.rates.low)

    @property
    def tax_high(self) -> Decimal:
        """Tax above the bracket."""
        return money(max(self.taxable - self.rates.bracket, ZERO) * self.rates.high)

    @property
    def tax(self) -> Decimal:
        """Total Vpb for the year."""
        return self.tax_low + self.tax_high

    @property
    def to_pay(self) -> Decimal:
        """Still to pay after provisional assessments (negative = refund)."""
        return self.tax - self.estimate.provisional_paid


def _participation_income(company: Company, start: dt.date, end: dt.date) -> Decimal:
    """Credit balance of the participation income account over a period.

    Args:
        company: The company.
        start: First date.
        end: Last date.

    Returns:
        Income (credit-positive).
    """
    agg = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__date__gte=start,
            entry__date__lte=end,
            ledger_account__system_key="participation_income",
        )
        .exclude(entry__source=JournalEntry.Source.CLOSING)
        .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return agg["c"] - agg["d"]


def _vpb_charge(company: Company, start: dt.date, end: dt.date) -> Decimal:
    """Vpb booked as a cost over a period (debit-positive).

    Args:
        company: The company.
        start: First date.
        end: Last date.

    Returns:
        The charge.
    """
    agg = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__date__gte=start,
            entry__date__lte=end,
            ledger_account__system_key="vpb_expense",
        )
        .exclude(entry__source=JournalEntry.Source.CLOSING)
        .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return agg["d"] - agg["c"]


def member_figures(company: Company, year: int) -> MemberFigures:
    """Commercial figures of one company for a year.

    Args:
        company: The company.
        year: Financial year.

    Returns:
        Result before Vpb and participation income.
    """
    start, end = year_bounds(company, year)
    result = net_result(company, start, end) + _vpb_charge(company, start, end)
    return MemberFigures(company, result, _participation_income(company, start, end))


def unity_of_parent(company: Company) -> FiscalUnity | None:
    """The Vpb fiscal unity a company heads, if any.

    Args:
        company: The company.

    Returns:
        The unity or None.
    """
    return FiscalUnity.objects.filter(parent=company).first()


def unity_of_member(company: Company) -> FiscalUnity | None:
    """The Vpb fiscal unity a company is a (non-parent) member of, if any.

    Args:
        company: The company.

    Returns:
        The unity or None.
    """
    return FiscalUnity.objects.filter(members__company=company).first()


def estimate_for(company: Company, year: int) -> VpbEstimate:
    """Return the stored estimate inputs, creating an empty row on first use.

    Args:
        company: The company.
        year: Financial year.

    Returns:
        The estimate.
    """
    est, _ = VpbEstimate.objects.get_or_create(
        company=company, year=year, defaults={"account_id": company.account_id}
    )
    return est


def calculate(estimate: VpbEstimate) -> VpbCalculation:
    """Work out the Vpb for an estimate.

    Args:
        estimate: Stored inputs.

    Returns:
        The calculation. For a fiscal unity parent it covers every member
        whose unity started in or before the year.
    """
    company = estimate.company
    rates, known = rates_for(estimate.year)
    unity = unity_of_parent(company)
    if unity and unity.start_year > estimate.year:
        unity = None
    companies = [company]
    if unity:
        companies += [m.company for m in unity.members.select_related("company")]
    calc = VpbCalculation(
        estimate=estimate,
        members=[member_figures(c, estimate.year) for c in companies],
        rates=rates,
        rates_known=known,
        unity=unity,
        parent_unity=unity_of_member(company),
    )
    if not known:
        calc.notes.append(
            f"The Vpb rates for {estimate.year} are not in Ledgerax yet; the latest known "
            "rates are used."
        )
    return calc


def book_provision(estimate: VpbEstimate, user: User | None = None) -> JournalEntry:
    """Book the estimated Vpb as a cost on the last day of the year.

    Args:
        estimate: The estimate.
        user: Who books it.

    Returns:
        The posted entry (9500 Vpb cost to 1800 Vpb payable).

    Raises:
        PostingError: If it was already booked, the company is a fiscal unity
            member, there is no tax, or the year is closed.
    """
    if estimate.provision_entry_id:
        raise PostingError("The Vpb is already booked. Undo it first to book a new amount.")
    calc = calculate(estimate)
    if calc.parent_unity:
        raise PostingError(
            f"{estimate.company} is in {calc.parent_unity}: the parent books the Vpb."
        )
    if calc.tax <= 0:
        raise PostingError("There is no Vpb to book for this year.")
    company = estimate.company
    _, end = year_bounds(company, estimate.year)
    with transaction.atomic():
        entry = post_entry(
            company,
            end,
            f"Corporate income tax (Vpb) {estimate.year}, estimate",
            [
                Line(account=system_account(company, "vpb_expense"), debit=calc.tax),
                Line(account=system_account(company, "vpb_payable"), credit=calc.tax),
            ],
            source=JournalEntry.Source.TAX,
            reference=f"VPB{estimate.year}",
            user=user,
        )
        estimate.provision_entry = entry
        estimate.booked_tax = calc.tax
        estimate.booked_at = timezone.now()
        estimate.booked_by = user
        estimate.save(update_fields=["provision_entry", "booked_tax", "booked_at", "booked_by"])
        audit.record("vpb.book", obj=estimate, summary=f"Booked {estimate}: {calc.tax}")
    return entry


def undo_provision(estimate: VpbEstimate, user: User | None = None) -> None:
    """Reverse the booked Vpb charge so the estimate can be changed and booked again.

    Args:
        estimate: A booked estimate.
        user: Who undoes it.

    Raises:
        PostingError: If nothing is booked or the year is closed.
    """
    entry = estimate.provision_entry
    if entry is None:
        raise PostingError("Nothing is booked yet.")
    with transaction.atomic():
        estimate.provision_entry = None
        estimate.booked_tax = None
        estimate.booked_at, estimate.booked_by = None, None
        estimate.save(update_fields=["provision_entry", "booked_tax", "booked_at", "booked_by"])
        reverse_entry(entry, user=user, description=f"Undo {estimate} provision")
        audit.record("vpb.undo", obj=estimate, summary=f"Undid the booking of {estimate}")
