"""The EU one-stop shop (eenloketsysteem, Unieregeling) for sales to consumers.

A business that sells goods or digital services to consumers in other EU
countries owes the VAT of the consumer's country once those sales pass EUR
10,000 a year (all countries together, excluding VAT), or earlier by choice.
Instead of registering in each country it files one return a quarter with the
Belastingdienst.

The return lists, per country and rate, the taxable amount and the VAT, in
euros and cents: this return isn't rounded. A change to a quarter that was
filed goes in a later return as a correction per quarter and country, for up
to three years. Countries aren't offset against each other: a country with a
negative balance refunds that amount itself.

VAT of other countries stays on its own ledger account (``vat_oss``) and never
touches the Dutch VAT return; booking the payment on that account clears it.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

from ledgerax.books.posting import PostingError
from ledgerax.books.tax import line_rate
from ledgerax.books.vat import EU_COUNTRIES, OSS_CODES, VatCode
from ledgerax.core import audit
from ledgerax.core.money import ZERO, vat_on_net
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.eu_rates import country_name, rate_type, vat_prefix
from ledgerax.vatschemes.models import OssFiling, period_label
from ledgerax.vatschemes.periods import (
    add_quarters,
    filing_deadline,
    quarter_bounds,
    quarter_of,
)
from ledgerax.vatschemes.status import oss_active, scheme_of

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Yearly sales to EU consumers up to which Dutch VAT may be charged.
OSS_THRESHOLD = Decimal(10000)
#: Years after the original deadline in which a return can still be corrected.
CORRECTION_YEARS = 3

#: Treatments of goods and digital services sold to consumers at a Dutch rate.
_DUTCH_CODES = frozenset({"S21", "S9", "SOT", "S0", "SKR"})


@dataclass(frozen=True)
class ConsumerSales:
    """Cross-border sales to EU consumers in one calendar year.

    Attributes:
        year: Calendar year.
        total: Goods and digital services, excluding VAT.
        unclear: Sales to those consumers without a product or service on the
            line, so Ledgerax can't tell whether they count.
    """

    year: int
    total: Decimal
    unclear: Decimal

    @property
    def percent(self) -> int:
        """Share of the EUR 10,000 threshold used, 0 to 100."""
        return max(0, min(100, int(self.total * 100 / OSS_THRESHOLD)))

    @property
    def is_over(self) -> bool:
        """True when the threshold is passed."""
        return self.total > OSS_THRESHOLD


def consumer_sales(company: Company, year: int) -> ConsumerSales:
    """Add up a year's sales that count for the EUR 10,000 threshold.

    Args:
        company: The company.
        year: Calendar year.

    Returns:
        The totals, credit notes deducted.
    """
    from ledgerax.catalog.models import Item
    from ledgerax.sales.models import Invoice, InvoiceLine

    lines = (
        InvoiceLine.objects.filter(
            invoice__company=company,
            invoice__issue_date__year=year,
            invoice__contact__country__in=EU_COUNTRIES,
            invoice__contact__vat_number="",
            vat_code__in=OSS_CODES | _DUTCH_CODES,
        )
        .exclude(invoice__status=Invoice.Status.DRAFT)
        .select_related("invoice", "item")
    )
    total = unclear = ZERO
    for ln in lines:
        amount = ln.net_amount * ln.invoice.sign
        if ln.vat_code in OSS_CODES or (ln.item and ln.item.kind != Item.Kind.SERVICE):
            total += amount
        elif ln.item is None:
            unclear += amount
    return ConsumerSales(year, total, unclear)


@dataclass(frozen=True)
class OssRow:
    """One row of the return: a country, a rate and what was sold (part 2).

    Attributes:
        country: ISO code of the consumer's country.
        is_goods: Goods sent from the Netherlands (2b) rather than services (2a).
        rate: VAT percentage.
        base: Taxable amount.
        vat: VAT.
    """

    country: str
    is_goods: bool
    rate: Decimal
    base: Decimal
    vat: Decimal

    @property
    def rate_type(self) -> str:
        """Standard or reduced rate, as the form asks."""
        return rate_type(self.country, self.rate)

    @property
    def name(self) -> str:
        """Country name."""
        return country_name(self.country)

    @property
    def form_code(self) -> str:
        """Country code as EU forms write it (EL for Greece)."""
        return vat_prefix(self.country)


@dataclass(frozen=True)
class OssCorrection:
    """A change to a quarter that was already filed (part 3).

    Attributes:
        start: First day of the corrected quarter.
        country: ISO code.
        vat: Difference in VAT.
        too_old: The three years are over: settle it with that country directly.
    """

    start: dt.date
    country: str
    vat: Decimal
    too_old: bool = False

    @property
    def label(self) -> str:
        """The corrected quarter in words."""
        return "Q{1} {0}".format(*quarter_of(self.start))

    @property
    def name(self) -> str:
        """Country name."""
        return country_name(self.country)


@dataclass(frozen=True)
class OssBalance:
    """What is due to one country (part 4).

    Attributes:
        country: ISO code.
        vat: VAT of this quarter and corrections together.
    """

    country: str
    vat: Decimal

    @property
    def name(self) -> str:
        """Country name."""
        return country_name(self.country)


@dataclass
class OssReturn:
    """The one-stop-shop return of one quarter.

    Attributes:
        company: The company.
        year: Calendar year.
        quarter: 1 to 4.
        rows: Part 2, by country.
        corrections: Part 3.
        filing: Set once it was marked filed.
    """

    company: Company
    year: int
    quarter: int
    rows: list[OssRow] = field(default_factory=list)
    corrections: list[OssCorrection] = field(default_factory=list)
    filing: OssFiling | None = None

    @property
    def start(self) -> dt.date:
        """First day of the quarter."""
        return quarter_bounds(self.year, self.quarter)[0]

    @property
    def end(self) -> dt.date:
        """Last day of the quarter."""
        return quarter_bounds(self.year, self.quarter)[1]

    @property
    def label(self) -> str:
        """The quarter in words."""
        return period_label(self.start, self.end)

    @property
    def due_date(self) -> dt.date:
        """Deadline for filing and paying."""
        return filing_deadline(self.end)

    @property
    def services(self) -> list[OssRow]:
        """Part 2a: services from the Netherlands."""
        return [r for r in self.rows if not r.is_goods]

    @property
    def goods(self) -> list[OssRow]:
        """Part 2b: goods sent from the Netherlands."""
        return [r for r in self.rows if r.is_goods]

    @property
    def is_nil(self) -> bool:
        """True without sales or corrections: a nil return is still due."""
        return not self.rows and not self.corrections

    @property
    def base(self) -> Decimal:
        """Taxable amount of the quarter."""
        return sum((r.base for r in self.rows), ZERO)

    @property
    def vat(self) -> Decimal:
        """VAT of the quarter, before corrections."""
        return sum((r.vat for r in self.rows), ZERO)

    @property
    def balances(self) -> list[OssBalance]:
        """Part 4: the balance per country, corrections included."""
        out: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for r in self.rows:
            out[r.country] += r.vat
        for c in self.corrections:
            if not c.too_old:
                out[c.country] += c.vat
        return [OssBalance(k, v) for k, v in sorted(out.items(), key=lambda i: country_name(i[0]))]

    @property
    def due(self) -> Decimal:
        """Part 5: VAT to pay. Negative balances aren't offset against other countries."""
        return sum((b.vat for b in self.balances if b.vat > 0), ZERO)

    @property
    def refunds(self) -> list[OssBalance]:
        """Countries that owe the company money back."""
        return [b for b in self.balances if b.vat < 0]

    def has_ended(self, today: dt.date) -> bool:
        """Tell whether the quarter is over.

        Args:
            today: Reference date.

        Returns:
            True from the day after its last day.
        """
        return self.end < today


Totals = dict[tuple[int, int], dict[tuple[str, bool, Decimal], list[Decimal]]]


def oss_totals(company: Company) -> Totals:
    """Taxable amount and VAT per quarter, country, kind and rate, from final invoices.

    VAT is worked out per invoice and rate, exactly as on the invoice and in
    the ledger. A credit note for an invoice belongs to the quarter of that
    invoice, so crediting something from a filed quarter gives a correction.

    Args:
        company: The company.

    Returns:
        ``{(year, quarter): {(country, is goods, rate): [base, VAT]}}``.
    """
    from ledgerax.sales.models import Invoice, InvoiceLine

    per_invoice: dict[tuple[int, str, Decimal], list] = {}
    lines = (
        InvoiceLine.objects.filter(invoice__company=company, vat_code__in=OSS_CODES)
        .exclude(invoice__status=Invoice.Status.DRAFT)
        .select_related("invoice__credited_invoice", "invoice__contact", "tax_rate")
    )
    for ln in lines:
        key = (ln.invoice_id, ln.vat_code, line_rate(ln))
        per_invoice.setdefault(key, [ln, ZERO])[1] += ln.net_amount
    out: Totals = defaultdict(lambda: defaultdict(lambda: [ZERO, ZERO]))
    for (_, code, rate), (ln, net) in per_invoice.items():
        inv = ln.invoice
        source = inv.credited_invoice or inv
        country = ln.tax_rate.country if ln.tax_rate else inv.contact.country
        total = out[quarter_of(source.issue_date)][
            (country, code == VatCode.SALES_OSS_GOODS.value, rate)
        ]
        total[0] += net * inv.sign
        total[1] += vat_on_net(net, rate) * inv.sign
    return out


def _filed_vat(filings: Iterable[OssFiling]) -> dict[tuple[dt.date, str], Decimal]:
    """VAT filed so far per quarter and country, corrections included.

    Args:
        filings: The company's filed returns.

    Returns:
        ``{(first day of the quarter, country): VAT}``.
    """
    out: dict[tuple[dt.date, str], Decimal] = defaultdict(lambda: ZERO)
    for f in filings:
        for row in f.figures.get("rows", []):
            out[(f.start, row["country"])] += Decimal(row["vat"])
        for row in f.figures.get("corrections", []):
            out[(dt.date.fromisoformat(row["start"]), row["country"])] += Decimal(row["vat"])
    return out


def _corrections(totals: Totals, filings: list[OssFiling], today: dt.date) -> list[OssCorrection]:
    """Compare every filed quarter with what the invoices say now.

    Args:
        totals: See :func:`oss_totals`.
        filings: The company's filed returns.
        today: Reference date for the three-year limit.

    Returns:
        The differences, oldest quarter first.
    """
    filed = _filed_vat(filings)
    out = []
    for f in sorted(filings, key=lambda f: f.start):
        now: dict[str, Decimal] = defaultdict(lambda: ZERO)
        for (country, _, _), (_, vat) in totals.get(quarter_of(f.start), {}).items():
            now[country] += vat
        for country in sorted(set(now) | {c for start, c in filed if start == f.start}):
            diff = now[country] - filed.get((f.start, country), ZERO)
            if diff:
                deadline = filing_deadline(f.end)
                too_old = (today.year - CORRECTION_YEARS, today.month, today.day) > (
                    deadline.year,
                    deadline.month,
                    deadline.day,
                )
                out.append(OssCorrection(f.start, country, diff, too_old))
    return out


def _correction_quarter(filings: list[OssFiling], today: dt.date) -> tuple[int, int] | None:
    """The return that carries the corrections: the first one still in time.

    Args:
        filings: The company's filed returns.
        today: Reference date.

    Returns:
        ``(year, quarter)``, or None when nothing was filed yet.
    """
    if not filings:
        return None
    key = add_quarters(*quarter_of(max(f.start for f in filings)), 1)
    while filing_deadline(quarter_bounds(*key)[1]) < today:
        key = add_quarters(*key, 1)
    return key


def _rows(found: dict[tuple[str, bool, Decimal], list[Decimal]]) -> list[OssRow]:
    """Turn one quarter's totals into rows.

    Args:
        found: ``{(country, is goods, rate): [base, VAT]}``.

    Returns:
        The rows with an amount, by country and rate.
    """
    rows = [OssRow(c, g, r, base, vat) for (c, g, r), (base, vat) in found.items() if base or vat]
    return sorted(rows, key=lambda r: (r.name, r.is_goods, -r.rate))


def returns_for(
    company: Company, quarters: Iterable[tuple[int, int]], today: dt.date | None = None
) -> list[OssReturn]:
    """The one-stop-shop returns of a number of quarters.

    Args:
        company: The company.
        quarters: ``(year, quarter)`` pairs.
        today: Reference date (defaults to today).

    Returns:
        One return per quarter, in the order asked. Filed ones show the
        figures as filed.
    """
    today = today or dt.date.today()
    totals = oss_totals(company)
    filings = list(OssFiling.objects.filter(company=company))
    by_start = {f.start: f for f in filings}
    target = _correction_quarter(filings, today)
    out = []
    for year, quarter in quarters:
        filing = by_start.get(quarter_bounds(year, quarter)[0])
        if filing:
            rows = [
                OssRow(
                    r["country"],
                    r["is_goods"],
                    Decimal(r["rate"]),
                    Decimal(r["base"]),
                    Decimal(r["vat"]),
                )
                for r in filing.figures.get("rows", [])
            ]
            fixes = [
                OssCorrection(dt.date.fromisoformat(c["start"]), c["country"], Decimal(c["vat"]))
                for c in filing.figures.get("corrections", [])
            ]
            out.append(OssReturn(company, year, quarter, rows, fixes, filing))
            continue
        fixes = _corrections(totals, filings, today) if (year, quarter) == target else []
        out.append(OssReturn(company, year, quarter, _rows(totals.get((year, quarter), {})), fixes))
    return out


def mark_filed(
    company: Company,
    year: int,
    quarter: int,
    reference: str = "",
    user: User | None = None,
    today: dt.date | None = None,
) -> OssFiling:
    """Record that a return was filed, keeping its figures.

    Args:
        company: The company.
        year: Calendar year.
        quarter: 1 to 4.
        reference: Reference from the receipt.
        user: Who filed it.
        today: Reference date (defaults to today).

    Returns:
        The filing.

    Raises:
        PostingError: If it was filed already, the quarter isn't over, or the
            company wasn't in the one-stop shop then.
    """
    today = today or dt.date.today()
    with transaction.atomic():
        Company.objects.select_for_update().get(pk=company.pk)
        ret = returns_for(company, [(year, quarter)], today)[0]
        if ret.filing:
            raise PostingError(f"The OSS return {ret.label} is already filed.")
        if not ret.has_ended(today):
            raise PostingError(f"{ret.label} runs until {ret.end:%d-%m-%Y}.")
        if ret.is_nil and not oss_active(scheme_of(company), ret.start, ret.end):
            raise PostingError(f"You were not in the one-stop shop in {ret.label}.")
        filing = OssFiling.objects.create(
            account_id=company.account_id,
            company=company,
            start=ret.start,
            end=ret.end,
            reference=reference[:60],
            filed_by=user,
            figures={
                "rows": [
                    {
                        "country": r.country,
                        "is_goods": r.is_goods,
                        "rate": str(r.rate),
                        "base": str(r.base),
                        "vat": str(r.vat),
                    }
                    for r in ret.rows
                ],
                "corrections": [
                    {"start": c.start.isoformat(), "country": c.country, "vat": str(c.vat)}
                    for c in ret.corrections
                    if not c.too_old
                ],
                "due": str(ret.due),
            },
        )
        audit.record(
            "oss.filed", obj=filing, summary=f"Marked {filing} of {company} as filed: {ret.due}"
        )
    return filing


def undo_filed(company: Company, year: int, quarter: int) -> None:
    """Take back "filed" on the last filed return, e.g. when it was clicked by mistake.

    Args:
        company: The company.
        year: Calendar year.
        quarter: 1 to 4.

    Raises:
        PostingError: If it isn't filed or a later one is.
    """
    start, _ = quarter_bounds(year, quarter)
    filing = OssFiling.objects.filter(company=company, start=start).first()
    if filing is None:
        raise PostingError("That OSS return isn't marked filed.")
    if OssFiling.objects.filter(company=company, start__gt=start).exists():
        raise PostingError("A later OSS return is already filed; undo that one first.")
    audit.record("oss.reopened", obj=filing, summary=f"Undid filing of {filing} of {company}")
    filing.delete()
