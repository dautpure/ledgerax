"""The small business scheme (kleineondernemersregeling, KOR).

Rules as published by the Belastingdienst (read 26 December 2026):

* at most EUR 20,000 turnover in the calendar year of joining and in the year
  before; the limit counts supplies taxed in the Netherlands (0% and domestic
  reverse charge included), not sales taxed abroad, VAT on private use or the
  sale of business assets;
* it starts on the first day of a VAT return period; the application must
  arrive at least 4 weeks earlier;
* it ends with the sale that takes the turnover over the limit (that whole
  sale is taxed), or on request from the first day of a return period, again
  at least 4 weeks ahead;
* after leaving, joining again is not possible for the rest of that calendar
  year and the whole next one.

Services to EU businesses fall outside the exemption: they are taxed in the
customer's country, so they still go on the ICP listing and in box 3b. VAT
reverse-charged to the business is declared too, without deducting it. For
those quarters an incidental VAT return is needed (:func:`duty_quarters`).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum

from ledgerax.books.models import JournalLine, LedgerAccount, VatPeriod
from ledgerax.books.vat import ICP_CODES, REVERSE_PURCHASE_CODES, VatCode
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.models import VatScheme
from ledgerax.vatschemes.periods import add_quarters, quarter_bounds, quarter_of

#: Turnover limit per calendar year. The evaluation sent to parliament in
#: November 2026 advises a higher limit; add a year here once it is law.
KOR_LIMITS: dict[int, Decimal] = {}
KOR_LIMIT = Decimal(20000)
#: The request must be in at least 4 weeks before the date. The Belastingdienst
#: publishes 3 December for 1 January and 3 March for 1 April: 29 days.
NOTICE = dt.timedelta(days=29)

#: Treatments that count towards the limit: everything taxed (or exempted by
#: the KOR) in the Netherlands.
COUNTED_CODES = frozenset({"S21", "S9", "SOT", "S0", "SRC", "SEG", "SEX", "SKR"})
#: Treatments that charge Dutch VAT.
CHARGING_CODES = frozenset({"S21", "S9", "SOT"})
#: Ledger postings that need an incidental VAT return under the KOR.
DUTY_CODES = frozenset({VatCode.SALES_EU.value}) | REVERSE_PURCHASE_CODES


def kor_limit(year: int) -> Decimal:
    """The turnover limit of a calendar year.

    Args:
        year: Calendar year.

    Returns:
        The limit in euros.
    """
    return KOR_LIMITS.get(year, KOR_LIMIT)


def kor_turnover(company: Company, year: int) -> Decimal:
    """Turnover of a calendar year that counts for the KOR, from the ledger.

    Args:
        company: The company.
        year: Calendar year.

    Returns:
        The net amount.
    """
    agg = JournalLine.objects.filter(
        entry__company=company,
        entry__date__year=year,
        ledger_account__type=LedgerAccount.Type.REVENUE,
        vat_code__in=COUNTED_CODES,
    ).aggregate(c=Sum("credit"), d=Sum("debit"))
    return (agg["c"] or ZERO) - (agg["d"] or ZERO)


@dataclass(frozen=True)
class YearMeter:
    """How full the KOR limit is in one year.

    Attributes:
        year: Calendar year.
        turnover: Turnover that counts.
        limit: The limit.
    """

    year: int
    turnover: Decimal
    limit: Decimal

    @property
    def left(self) -> Decimal:
        """Room left under the limit (negative when over it)."""
        return self.limit - self.turnover

    @property
    def is_over(self) -> bool:
        """True when the turnover is over the limit."""
        return self.turnover > self.limit

    @property
    def percent(self) -> int:
        """Share of the limit used, 0 to 100, for the bar."""
        return max(0, min(100, int(self.turnover * 100 / self.limit)))

    @property
    def is_near(self) -> bool:
        """True from 80% of the limit."""
        return self.percent >= 80


def meters(company: Company, year: int) -> list[YearMeter]:
    """The limit in a year and the year before, which both count for joining.

    Args:
        company: The company.
        year: The current year.

    Returns:
        This year, then last year.
    """
    return [YearMeter(y, kor_turnover(company, y), kor_limit(y)) for y in (year, year - 1)]


@dataclass(frozen=True)
class StartOption:
    """A date on which the KOR can start.

    Attributes:
        start: First day of the quarter.
        apply_by: Last day the application can arrive.
    """

    start: dt.date
    apply_by: dt.date


def earliest_return(scheme: VatScheme | None) -> dt.date | None:
    """First day a company that left the KOR may join again.

    Args:
        scheme: Its scheme dates, if any.

    Returns:
        1 January after the full calendar year that follows the year it left,
        or None if it never left.
    """
    if scheme is None or scheme.kor_until is None:
        return None
    # Leaving on 31 December means the first day outside is in the next year.
    left = scheme.kor_until + dt.timedelta(days=1)
    return dt.date(left.year + 2, 1, 1)


def start_options(scheme: VatScheme | None, today: dt.date, count: int = 3) -> list[StartOption]:
    """The next quarters in which the KOR can still start.

    Args:
        scheme: The company's scheme dates, if any.
        today: Reference date.
        count: How many to give.

    Returns:
        The options, soonest first.
    """
    wait = earliest_return(scheme)
    year, quarter = quarter_of(today)
    out: list[StartOption] = []
    while len(out) < count:
        year, quarter = add_quarters(year, quarter, 1)
        start, _ = quarter_bounds(year, quarter)
        if start - NOTICE >= today and (wait is None or start >= wait):
            out.append(StartOption(start, start - NOTICE))
    return out


def duty_quarters(company: Company, scheme: VatScheme | None) -> set[tuple[int, int]]:
    """Quarters with postings that need a VAT return even under the KOR.

    Args:
        company: The company.
        scheme: Its scheme dates, if any (only quarters from its start count).

    Returns:
        ``(year, quarter)`` pairs.
    """
    lines = JournalLine.objects.filter(entry__company=company, vat_code__in=DUTY_CODES)
    if scheme and scheme.kor_from:
        lines = lines.filter(entry__date__gte=scheme.kor_from)
        if scheme.kor_until:
            lines = lines.filter(entry__date__lte=scheme.kor_until)
    return set(
        lines.values_list("entry__vat_period__year", "entry__vat_period__quarter").distinct()
    )


@dataclass(frozen=True)
class DutyQuarter:
    """A quarter under the KOR with something to declare.

    Attributes:
        year: Calendar year.
        quarter: 1 to 4.
        has_icp: Services to EU businesses: box 3b and the ICP listing.
        has_reverse: VAT reverse-charged to the company: declare and pay it.
        is_filed: The quarter's VAT return is marked filed.
    """

    year: int
    quarter: int
    has_icp: bool
    has_reverse: bool
    is_filed: bool = False


def duties(company: Company, scheme: VatScheme | None) -> list[DutyQuarter]:
    """The quarters that need an incidental VAT return, newest first.

    Args:
        company: The company.
        scheme: Its scheme dates, if any.

    Returns:
        One row per quarter.
    """
    filed = set(
        VatPeriod.objects.filter(company=company, status=VatPeriod.Status.FILED).values_list(
            "year", "quarter"
        )
    )
    out = []
    for year, quarter in sorted(duty_quarters(company, scheme), reverse=True):
        codes = set(
            JournalLine.objects.filter(
                entry__company=company,
                entry__vat_period__year=year,
                entry__vat_period__quarter=quarter,
                vat_code__in=DUTY_CODES,
            ).values_list("vat_code", flat=True)
        )
        out.append(
            DutyQuarter(
                year,
                quarter,
                bool(codes & ICP_CODES),
                bool(codes & REVERSE_PURCHASE_CODES),
                (year, quarter) in filed,
            )
        )
    return out


@dataclass(frozen=True)
class Conflicts:
    """Postings dated under the KOR that still charge or deduct VAT.

    Attributes:
        charged: Number of sales entries with Dutch VAT.
        deducted: Number of purchase entries with deducted input VAT.
    """

    charged: int
    deducted: int

    @property
    def any(self) -> bool:
        """True when there is something to correct."""
        return bool(self.charged or self.deducted)


def conflicts(company: Company, scheme: VatScheme | None) -> Conflicts:
    """Find postings that don't fit the KOR dates, e.g. after joining later than booked.

    Reversed entries and their reversals are left out, and so are credit notes
    with the invoice they cancel: together they are zero.

    Args:
        company: The company.
        scheme: Its scheme dates, if any.

    Returns:
        The counts.
    """
    if scheme is None or scheme.kor_from is None:
        return Conflicts(0, 0)
    from ledgerax.sales.models import Invoice

    invoices = Invoice.objects.filter(
        company=company,
        kind=Invoice.Kind.INVOICE,
        issue_date__gte=scheme.kor_from,
        lines__vat_code__in=CHARGING_CODES,
    ).exclude(status__in=[Invoice.Status.DRAFT, Invoice.Status.CREDITED])
    lines = JournalLine.objects.filter(
        entry__company=company,
        entry__date__gte=scheme.kor_from,
        entry__reversal_of__isnull=True,
        entry__reversed_by__isnull=True,
        ledger_account__system_key="vat_input",
    ).exclude(vat_code="")
    if scheme.kor_until:
        invoices = invoices.filter(issue_date__lte=scheme.kor_until)
        lines = lines.filter(entry__date__lte=scheme.kor_until)
    return Conflicts(invoices.distinct().count(), lines.values("entry_id").distinct().count())
