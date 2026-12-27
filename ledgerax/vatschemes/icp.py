"""The ICP listing (opgaaf intracommunautaire prestaties).

Layout of the official form: the customers with their VAT number and the
total of goods and services (question 3), and corrections of earlier listings
(question 2: period, VAT number, difference). Amounts are whole euros.

What a period contains follows the invoice date, credit notes included. The
listing is filed per quarter, unless the *goods* supplied to EU businesses
pass EUR 50,000 in the quarter or one of the four before it: then it is filed
per month (:func:`filing_ranges`).

Once a listing is marked filed its figures are kept. When the books later say
something else for that period (a late invoice, a corrected VAT number), the
difference appears as a correction on the next listing.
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
from ledgerax.books.vat import ICP_CODES, VatCode
from ledgerax.books.vat_return import form_amount
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.models import IcpFiling, period_label
from ledgerax.vatschemes.periods import (
    add_quarters,
    filing_deadline,
    month_end,
    quarter_bounds,
    quarter_of,
)
from ledgerax.vatschemes.vat_ids import clean_vat_id, vat_id_problem

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Goods to EU businesses per quarter above which the listing goes monthly.
MONTHLY_THRESHOLD = Decimal(50000)


@dataclass
class IcpLine:
    """One customer on the listing (question 3).

    Attributes:
        country: The customer's country code.
        vat_number: VAT number including its country prefix.
        names: Names of the customers with this number.
        contact_id: One of those customers, for the link.
        goods: Goods supplied, in cents.
        services: Services supplied, in cents.
        problem: What is wrong with the VAT number, if anything.
    """

    country: str
    vat_number: str
    names: list[str]
    contact_id: int
    goods: Decimal = ZERO
    services: Decimal = ZERO
    problem: str = ""

    @property
    def key(self) -> str:
        """Identity of the line: the VAT number, or the customer while it is missing."""
        return self.vat_number or f"?{self.contact_id}"

    @property
    def prefix(self) -> str:
        """Country code of the VAT number, as the form asks it (EL for Greece)."""
        return self.vat_number[:2] or self.country

    @property
    def number(self) -> str:
        """The VAT number without its country code."""
        return self.vat_number[2:]

    @property
    def form_goods(self) -> Decimal:
        """Goods in whole euros."""
        return form_amount(self.goods)

    @property
    def form_services(self) -> Decimal:
        """Services in whole euros."""
        return form_amount(self.services)

    @property
    def form_total(self) -> Decimal:
        """Goods and services in whole euros."""
        return self.form_goods + self.form_services


@dataclass(frozen=True)
class IcpCorrection:
    """A difference with an earlier filed listing (question 2).

    Attributes:
        start: First day of the corrected period.
        label: That period in words.
        vat_number: The VAT number concerned.
        goods: Difference in goods, whole euros.
        services: Difference in services, whole euros.
    """

    start: dt.date
    label: str
    vat_number: str
    goods: Decimal
    services: Decimal

    @property
    def total(self) -> Decimal:
        """The whole difference."""
        return self.goods + self.services


@dataclass
class IcpListing:
    """The listing of one company for one period.

    Attributes:
        company: The company.
        start: First day.
        end: Last day.
        lines: Question 3, one line per VAT number.
        corrections: Question 2.
        filing: Set once it was marked filed.
    """

    company: Company
    start: dt.date
    end: dt.date
    lines: list[IcpLine] = field(default_factory=list)
    corrections: list[IcpCorrection] = field(default_factory=list)
    filing: IcpFiling | None = None

    @property
    def label(self) -> str:
        """The period in words."""
        return period_label(self.start, self.end)

    @property
    def due_date(self) -> dt.date:
        """Deadline for filing."""
        return filing_deadline(self.end)

    @property
    def is_needed(self) -> bool:
        """True when there is something to file; an empty period needs no listing."""
        return bool(self.lines or self.corrections)

    @property
    def problems(self) -> list[IcpLine]:
        """Lines whose VAT number is missing or can't be right."""
        return [ln for ln in self.lines if ln.problem]

    @property
    def goods(self) -> Decimal:
        """Total goods in whole euros."""
        return sum((ln.form_goods for ln in self.lines), Decimal(0))

    @property
    def services(self) -> Decimal:
        """Total services in whole euros."""
        return sum((ln.form_services for ln in self.lines), Decimal(0))

    @property
    def total(self) -> Decimal:
        """Total of question 3 in whole euros."""
        return self.goods + self.services

    @property
    def exact_total(self) -> Decimal:
        """Total of question 3 in cents, to compare with box 3b."""
        return sum((ln.goods + ln.services for ln in self.lines), ZERO)

    def has_ended(self, today: dt.date) -> bool:
        """Tell whether the period is over.

        Args:
            today: Reference date.

        Returns:
            True from the day after its last day.
        """
        return self.end < today


@dataclass(frozen=True)
class IcpSale:
    """One invoice line to an EU business.

    Attributes:
        day: Invoice date.
        contact_id: The customer.
        name: Customer name.
        country: Customer country.
        vat_number: Customer VAT number, cleaned.
        is_goods: Goods rather than a service.
        amount: Net amount, negative on a credit note.
    """

    day: dt.date
    contact_id: int
    name: str
    country: str
    vat_number: str
    is_goods: bool
    amount: Decimal


def icp_sales(company: Company) -> list[IcpSale]:
    """Every final invoice and credit note line to an EU business.

    A line with the general EU rate (``SEU``) and a product counts as goods:
    invoices from before goods had their own rate are read that way.

    Args:
        company: The company.

    Returns:
        The lines, by date.
    """
    from ledgerax.catalog.models import Item
    from ledgerax.sales.models import Invoice, InvoiceLine

    rows = (
        InvoiceLine.objects.filter(invoice__company=company, vat_code__in=ICP_CODES)
        .exclude(invoice__status=Invoice.Status.DRAFT)
        .select_related("invoice__contact", "item")
        .order_by("invoice__issue_date", "id")
    )
    return [
        IcpSale(
            day=ln.invoice.issue_date,
            contact_id=ln.invoice.contact_id,
            name=ln.invoice.contact.name,
            country=ln.invoice.contact.country,
            vat_number=clean_vat_id(ln.invoice.contact.vat_number),
            is_goods=ln.vat_code == VatCode.SALES_EU_GOODS.value
            or bool(ln.item and ln.item.kind == Item.Kind.PRODUCT),
            amount=ln.net_amount * ln.invoice.sign,
        )
        for ln in rows
    ]


def books_total(company: Company, year: int, quarter: int) -> Decimal:
    """What the invoices say was sold to EU businesses in a quarter, to check box 3b.

    Args:
        company: The company.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The exact net amount, whether the listing was filed or not.
    """
    start, end = quarter_bounds(year, quarter)
    return sum((s.amount for s in icp_sales(company) if start <= s.day <= end), ZERO)


def _lines(sales: Iterable[IcpSale], start: dt.date, end: dt.date) -> list[IcpLine]:
    """Add up the sales of a period per VAT number.

    Args:
        sales: The company's EU sales.
        start: First day.
        end: Last day.

    Returns:
        Lines with an amount, by country and name.
    """
    found: dict[str, IcpLine] = {}
    for s in sales:
        if not start <= s.day <= end:
            continue
        line = IcpLine(
            s.country,
            s.vat_number,
            [s.name],
            s.contact_id,
            problem=vat_id_problem(s.country, s.vat_number),
        )
        line = found.setdefault(line.key, line)
        if s.name not in line.names:
            line.names.append(s.name)
        if s.is_goods:
            line.goods += s.amount
        else:
            line.services += s.amount
    return sorted(
        (ln for ln in found.values() if ln.goods or ln.services),
        key=lambda ln: (ln.country, ln.names[0]),
    )


def _computed_ranges(goods: dict[tuple[int, int], Decimal], year: int, q: int) -> list[range]:
    """Months per listing in a quarter, from the goods supplied.

    Args:
        goods: Goods to EU businesses per ``(year, month)``.
        year: Calendar year.
        q: 1 to 4.

    Returns:
        Ranges of months: one for the quarter, or up to three.
    """

    def quarter_total(y: int, n: int) -> Decimal:
        """Goods in one quarter."""
        return sum((goods.get((y, m), ZERO) for m in range(3 * n - 2, 3 * n + 1)), ZERO)

    first = 3 * q - 2
    whole = [range(first, first + 3)]
    monthly = [range(m, m + 1) for m in range(first, first + 3)]
    if any(quarter_total(*add_quarters(year, q, -n)) > MONTHLY_THRESHOLD for n in range(1, 5)):
        return monthly
    running = ZERO
    for i in range(3):
        running += goods.get((year, first + i), ZERO)
        if running > MONTHLY_THRESHOLD:
            # Passed in month 1: monthly; in month 2: two months, then one;
            # in month 3: the quarter as usual, monthly from the next one.
            return [monthly, [range(first, first + 2), range(first + 2, first + 3)], whole][i]
    return whole


def goods_per_month(sales: Iterable[IcpSale]) -> dict[tuple[int, int], Decimal]:
    """Goods supplied to EU businesses per month.

    Args:
        sales: The company's EU sales.

    Returns:
        ``{(year, month): amount}``.
    """
    out: dict[tuple[int, int], Decimal] = defaultdict(lambda: ZERO)
    for s in sales:
        if s.is_goods:
            out[(s.day.year, s.day.month)] += s.amount
    return dict(out)


def filing_ranges(
    goods: dict[tuple[int, int], Decimal],
    year: int,
    quarter: int,
    filed: Iterable[tuple[dt.date, dt.date]] = (),
) -> list[tuple[dt.date, dt.date]]:
    """The listings of a quarter: one, or per month above EUR 50,000 of goods.

    Listings already filed keep their period, whatever is invoiced later.

    Args:
        goods: See :func:`goods_per_month`.
        year: Calendar year.
        quarter: 1 to 4.
        filed: First and last days of filed listings.

    Returns:
        ``(first day, last day)`` per listing.
    """
    start, end = quarter_bounds(year, quarter)
    kept = [(a, b) for a, b in filed if start <= a <= end]
    taken = {m for a, b in kept for m in range(a.month, b.month + 1)}
    out = list(kept)
    for months in _computed_ranges(goods, year, quarter):
        free = [m for m in months if m not in taken]
        if len(free) == len(months):
            out.append((dt.date(year, free[0], 1), month_end(year, free[-1])))
        else:
            out += [(dt.date(year, m, 1), month_end(year, m)) for m in free]
    return sorted(out)


def _filed_totals(filings: Iterable[IcpFiling]) -> dict[tuple[dt.date, str], list[Decimal]]:
    """What was filed so far per period and VAT number, corrections included.

    Args:
        filings: The company's filed listings.

    Returns:
        ``{(first day of the period, VAT number): [goods, services]}``.
    """
    out: dict[tuple[dt.date, str], list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    for f in filings:
        for row in f.figures.get("lines", []):
            total = out[(f.start, row["vat_number"])]
            total[0] += Decimal(row["goods"])
            total[1] += Decimal(row["services"])
        for row in f.figures.get("corrections", []):
            total = out[(dt.date.fromisoformat(row["start"]), row["vat_number"])]
            total[0] += Decimal(row["goods"])
            total[1] += Decimal(row["services"])
    return out


def _corrections(sales: list[IcpSale], filings: list[IcpFiling]) -> list[IcpCorrection]:
    """Compare every filed period with what the books say now.

    Args:
        sales: The company's EU sales.
        filings: Its filed listings.

    Returns:
        The differences, oldest period first.
    """
    filed = _filed_totals(filings)
    out = []
    for f in sorted(filings, key=lambda f: f.start):
        now = {
            ln.vat_number: (ln.form_goods, ln.form_services)
            for ln in _lines(sales, f.start, f.end)
            if ln.vat_number
        }
        numbers = set(now) | {number for start, number in filed if start == f.start}
        for number in sorted(numbers):
            goods, services = now.get(number, (Decimal(0), Decimal(0)))
            old = filed.get((f.start, number), [Decimal(0), Decimal(0)])
            if goods != old[0] or services != old[1]:
                out.append(
                    IcpCorrection(f.start, f.label, number, goods - old[0], services - old[1])
                )
    return out


def _from_filing(company: Company, sales: list[IcpSale], filing: IcpFiling) -> IcpListing:
    """Rebuild a listing as it was filed.

    Args:
        company: The company.
        sales: Its EU sales, for the customer links.
        filing: The filed listing.

    Returns:
        The listing with the filed figures.
    """
    by_number = {s.vat_number: s for s in sales}
    lines = []
    for row in filing.figures.get("lines", []):
        s = by_number.get(row["vat_number"])
        lines.append(
            IcpLine(
                row["country"],
                row["vat_number"],
                list(row["names"]),
                s.contact_id if s else 0,
                Decimal(row["goods"]),
                Decimal(row["services"]),
            )
        )
    corrections = [
        IcpCorrection(
            dt.date.fromisoformat(row["start"]),
            row["label"],
            row["vat_number"],
            Decimal(row["goods"]),
            Decimal(row["services"]),
        )
        for row in filing.figures.get("corrections", [])
    ]
    return IcpListing(company, filing.start, filing.end, lines, corrections, filing)


def listings_for(
    company: Company, quarters: Iterable[tuple[int, int]], today: dt.date | None = None
) -> dict[tuple[int, int], list[IcpListing]]:
    """The ICP listings of one company for a number of quarters.

    Corrections of filed listings go on one listing: the first one after the
    last filed period that can still be filed in time, else the current one.

    Args:
        company: The company.
        quarters: ``(year, quarter)`` pairs.
        today: Reference date (defaults to today).

    Returns:
        The listings per quarter, in order.
    """
    today = today or dt.date.today()
    sales = icp_sales(company)
    filings = list(IcpFiling.objects.filter(company=company))
    by_start = {f.start: f for f in filings}
    goods = goods_per_month(sales)
    spans = [(f.start, f.end) for f in filings]
    target = _correction_start(goods, filings, today)
    out: dict[tuple[int, int], list[IcpListing]] = {}
    for year, quarter in quarters:
        rows = []
        for start, end in filing_ranges(goods, year, quarter, spans):
            filing = by_start.get(start)
            if filing:
                rows.append(_from_filing(company, sales, filing))
                continue
            fixes = _corrections(sales, filings) if start == target else []
            rows.append(IcpListing(company, start, end, _lines(sales, start, end), fixes))
        out[(year, quarter)] = rows
    return out


def _correction_start(
    goods: dict[tuple[int, int], Decimal], filings: list[IcpFiling], today: dt.date
) -> dt.date | None:
    """First day of the listing that carries the corrections.

    Args:
        goods: Goods per month.
        filings: The company's filed listings.
        today: Reference date.

    Returns:
        The day, or None when nothing was filed yet.
    """
    if not filings:
        return None
    last = max(f.start for f in filings)
    spans = [(f.start, f.end) for f in filings]
    year, quarter = quarter_of(last)
    while True:
        for start, end in filing_ranges(goods, year, quarter, spans):
            if start > last and filing_deadline(end) >= today:
                return start
        year, quarter = add_quarters(year, quarter, 1)


def mark_filed(
    company: Company,
    start: dt.date,
    reference: str = "",
    user: User | None = None,
    today: dt.date | None = None,
) -> IcpFiling:
    """Record that a listing was filed, keeping its figures.

    Args:
        company: The company.
        start: First day of the listing's period.
        reference: Reference from the receipt.
        user: Who filed it.
        today: Reference date (defaults to today).

    Returns:
        The filing.

    Raises:
        PostingError: If there is no such listing, it was filed already, its
            period isn't over, it is empty, or a VAT number is wrong.
    """
    today = today or dt.date.today()
    key = quarter_of(start)
    with transaction.atomic():
        Company.objects.select_for_update().get(pk=company.pk)
        listing = next(
            (x for x in listings_for(company, [key], today)[key] if x.start == start), None
        )
        if listing is None:
            raise PostingError("There is no ICP listing that starts on that day.")
        if listing.filing:
            raise PostingError(f"The ICP listing {listing.label} is already filed.")
        if not listing.has_ended(today):
            raise PostingError(f"{listing.label} runs until {listing.end:%d-%m-%Y}.")
        if not listing.is_needed:
            raise PostingError(f"There are no EU sales in {listing.label}: nothing to file.")
        if listing.problems:
            raise PostingError(
                f"{listing.problems[0].names[0]}: {listing.problems[0].problem} "
                "Correct the customer first."
            )
        filing = IcpFiling.objects.create(
            account_id=company.account_id,
            company=company,
            start=listing.start,
            end=listing.end,
            reference=reference[:60],
            filed_by=user,
            figures={
                "lines": [
                    {
                        "country": ln.country,
                        "vat_number": ln.vat_number,
                        "names": ln.names,
                        "goods": str(ln.form_goods),
                        "services": str(ln.form_services),
                    }
                    for ln in listing.lines
                ],
                "corrections": [
                    {
                        "start": c.start.isoformat(),
                        "label": c.label,
                        "vat_number": c.vat_number,
                        "goods": str(c.goods),
                        "services": str(c.services),
                    }
                    for c in listing.corrections
                ],
            },
        )
        audit.record("icp.filed", obj=filing, summary=f"Marked {filing} of {company} as filed")
    return filing


def undo_filed(company: Company, start: dt.date) -> None:
    """Take back "filed" on the last filed listing, e.g. when it was clicked by mistake.

    Args:
        company: The company.
        start: First day of the listing's period.

    Raises:
        PostingError: If it isn't filed or a later one is.
    """
    filing = IcpFiling.objects.filter(company=company, start=start).first()
    if filing is None:
        raise PostingError("That ICP listing isn't marked filed.")
    if IcpFiling.objects.filter(company=company, start__gt=start).exists():
        raise PostingError("A later ICP listing is already filed; undo that one first.")
    audit.record("icp.reopened", obj=filing, summary=f"Undid filing of {filing} of {company}")
    filing.delete()
