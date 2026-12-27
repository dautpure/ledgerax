"""Key figures of one company, read from the books.

Used by the dashboard (headline figures of the active company) and by the
group structure screen (a popup per company). Every amount comes from the
ledger or from open documents, so the figures always agree with the books.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from ledgerax.bank.models import BankTransaction
from ledgerax.books.models import VatPeriod
from ledgerax.books.reports import balance, vat_summary
from ledgerax.core.money import ZERO
from ledgerax.purchases.models import Bill
from ledgerax.purchases.services import payables_summary
from ledgerax.sales.models import Invoice
from ledgerax.sales.services import receivables_summary
from ledgerax.tenancy.models import Company
from ledgerax.timesheets.services import unbilled

#: How many days ahead a VAT return deadline counts as an open item.
VAT_DUE_SOON_DAYS = 31


def current_vat_period(company: Company, today: dt.date) -> VatPeriod:
    """The VAT period (quarter) that ``today`` falls in.

    Args:
        company: The company.
        today: Local date.

    Returns:
        The stored period, or an unsaved one when nothing was posted in it yet.
    """
    quarter = (today.month - 1) // 3 + 1
    period = VatPeriod.objects.filter(company=company, year=today.year, quarter=quarter).first()
    return period or VatPeriod(company=company, year=today.year, quarter=quarter)


def key_figures(company: Company, today: dt.date) -> dict[str, object]:
    """The dashboard's four headline figures, all read from the books.

    Args:
        company: The active company.
        today: Local date, which picks the current VAT quarter.

    Returns:
        Bank balance, receivables, payables, the VAT payable for the current
        quarter with its period, and the VAT of other EU countries still to
        pay through the one-stop shop.
    """
    period = current_vat_period(company, today)
    vat_payable = vat_summary(period)[1] if period.pk else ZERO
    return {
        "bank": balance(company, "bank"),
        "receivable": receivables_summary(company),
        "payable": payables_summary(company),
        "vat_period": period,
        "vat_payable": vat_payable,
        "vat_oss": -balance(company, "vat_oss"),
    }


@dataclass(frozen=True)
class FreeCash:
    """Bank balance less what is already owed: the cash the company can really use.

    Attributes:
        bank: Bank balance per the ledger.
        payable: Open supplier bills.
        vat_reserved: VAT to pay for the current quarter (zero for a refund),
            plus unpaid one-stop-shop VAT.
        net: ``bank - payable - vat_reserved``.
    """

    bank: Decimal
    payable: Decimal
    vat_reserved: Decimal
    net: Decimal


def free_cash(figures: dict[str, object]) -> FreeCash:
    """Work out the free cash from the dashboard figures.

    A VAT refund is not counted as cash until it is received.

    Args:
        figures: The result of :func:`key_figures`.

    Returns:
        The calculation.
    """
    bank = Decimal(str(figures["bank"]))
    payable = Decimal(str(figures["payable"]["open"]))  # type: ignore[index]
    vat = max(Decimal(str(figures["vat_payable"])), ZERO)
    vat += max(Decimal(str(figures["vat_oss"])), ZERO)
    return FreeCash(bank, payable, vat, bank - payable - vat)


@dataclass(frozen=True)
class Action:
    """One line of the dashboard's "Action needed" banner.

    Attributes:
        text: What is wrong, e.g. "€ 1.250,00 in supplier bills is overdue".
        link_text: The button text.
        url: Where to fix it.
    """

    text: str
    link_text: str
    url: str


def actions_needed(figures: dict[str, object], overdue_obligations: int) -> list[Action]:
    """The overdue things the dashboard banner points at, most urgent first.

    Args:
        figures: The result of :func:`key_figures`.
        overdue_obligations: Open compliance tasks past their deadline.

    Returns:
        Zero or more actions.
    """
    from django.urls import reverse

    from ledgerax.web.templatetags.ui import eur

    out = []
    if overdue_obligations:
        out.append(
            Action(
                f"{_plural(overdue_obligations, 'deadline')} overdue",
                "Open calendar",
                reverse("compliance:calendar"),
            )
        )
    payable = figures["payable"]["overdue"]  # type: ignore[index]
    if payable:
        out.append(
            Action(
                f"{eur(payable)} in supplier bills is overdue",
                "Review bills",
                f"{reverse('purchases:bills')}?status=open",
            )
        )
    receivable = figures["receivable"]["overdue"]  # type: ignore[index]
    if receivable:
        out.append(
            Action(
                f"{eur(receivable)} from customers is overdue",
                "Chase invoices",
                f"{reverse('sales:invoices')}?status=open",
            )
        )
    return out


@dataclass(frozen=True)
class OpenItem:
    """Something that needs attention in a company.

    Attributes:
        text: Plain-English description, e.g. "2 invoices overdue".
        tone: ``"danger"``, ``"warning"`` or ``"info"``; picks the badge colour.
    """

    text: str
    tone: str = "info"


@dataclass
class CompanySnapshot:
    """Key figures and open items of one company, for the group popup.

    Attributes:
        company: The company.
        bank: Bank balance per the ledger.
        receivable: Open amount owed by customers (credit notes deducted).
        receivable_overdue: Part of ``receivable`` past its due date.
        payable: Open amount owed to suppliers.
        payable_overdue: Part of ``payable`` past its due date.
        vat_period: The current VAT quarter.
        vat_payable: VAT to pay for that quarter (negative means a refund).
        draft_invoices: Invoices and credit notes not yet finalised.
        draft_bills: Bills entered but not yet booked.
        unbilled_hours: Billable hours not yet on an invoice.
        unbilled_amount: Their value at the entry rates.
        open_items: Things that need attention, most urgent first.
    """

    company: Company
    bank: Decimal = ZERO
    receivable: Decimal = ZERO
    receivable_overdue: Decimal = ZERO
    payable: Decimal = ZERO
    payable_overdue: Decimal = ZERO
    vat_period: VatPeriod | None = None
    vat_payable: Decimal = ZERO
    draft_invoices: int = 0
    draft_bills: int = 0
    unbilled_hours: Decimal = ZERO
    unbilled_amount: Decimal = ZERO
    open_items: list[OpenItem] = field(default_factory=list)


def _plural(n: int, word: str) -> str:
    """Return e.g. "1 invoice" or "3 invoices".

    Args:
        n: The count.
        word: Singular noun.

    Returns:
        The count with the noun in the right number.
    """
    return f"{n} {word}{'' if n == 1 else 's'}"


def company_snapshot(company: Company, today: dt.date) -> CompanySnapshot:
    """Collect the key figures and open items of one company.

    Must run inside the company's account RLS context (as every request does).

    Args:
        company: The company.
        today: Local date, which picks the VAT quarter and what is overdue.

    Returns:
        The snapshot.
    """
    figures = key_figures(company, today)
    receivable: dict[str, Decimal] = figures["receivable"]  # type: ignore[assignment]
    payable: dict[str, Decimal] = figures["payable"]  # type: ignore[assignment]
    period: VatPeriod = figures["vat_period"]  # type: ignore[assignment]
    time = list(unbilled(company))
    snap = CompanySnapshot(
        company=company,
        bank=figures["bank"],  # type: ignore[arg-type]
        receivable=receivable["open"],
        receivable_overdue=receivable["overdue"],
        payable=payable["open"],
        payable_overdue=payable["overdue"],
        vat_period=period,
        vat_payable=figures["vat_payable"],  # type: ignore[arg-type]
        draft_invoices=Invoice.objects.filter(company=company, status=Invoice.Status.DRAFT).count(),
        draft_bills=Bill.objects.filter(company=company, status=Bill.Status.DRAFT).count(),
        unbilled_hours=sum((t.hours for t in time), ZERO),
        unbilled_amount=sum((t.amount for t in time), ZERO),
    )
    snap.open_items = open_items(company, snap, today)
    return snap


def open_items(company: Company, snap: CompanySnapshot, today: dt.date) -> list[OpenItem]:
    """List what needs attention in a company, most urgent first.

    Covers overdue documents, VAT returns that are late or due within
    :data:`VAT_DUE_SOON_DAYS`, drafts, unbilled time and missing details that
    Dutch invoices require. The full compliance calendar arrives in phase 4.

    Args:
        company: The company.
        snap: Its figures (without open items).
        today: Local date.

    Returns:
        The open items.
    """
    items: list[OpenItem] = []
    overdue_invoices = Invoice.objects.filter(
        company=company,
        status=Invoice.Status.OPEN,
        kind=Invoice.Kind.INVOICE,
        due_date__lt=today,
    ).count()
    if overdue_invoices:
        items.append(OpenItem(f"{_plural(overdue_invoices, 'invoice')} overdue", "danger"))
    overdue_bills = Bill.objects.filter(
        company=company, status=Bill.Status.OPEN, due_date__lt=today
    ).count()
    if overdue_bills:
        items.append(OpenItem(f"{_plural(overdue_bills, 'bill')} overdue", "warning"))
    for period in VatPeriod.objects.filter(company=company, status=VatPeriod.Status.OPEN).order_by(
        "year", "quarter"
    ):
        if period.end >= today:
            continue  # quarter still running
        days = (period.due_date - today).days
        due = f"{period.due_date.day} {period.due_date:%b %Y}"
        if days < 0:
            items.append(OpenItem(f"VAT return {period} is late (due {due})", "danger"))
        elif days <= VAT_DUE_SOON_DAYS:
            items.append(OpenItem(f"VAT return {period} due {due}", "warning"))
    if snap.draft_invoices:
        items.append(OpenItem(f"{_plural(snap.draft_invoices, 'draft invoice')} to finalise"))
    if snap.draft_bills:
        items.append(OpenItem(f"{_plural(snap.draft_bills, 'draft bill')} to book"))
    to_match = (
        BankTransaction.objects.filter(company=company)
        .exclude(status=BankTransaction.Status.MATCHED)
        .count()
    )
    if to_match:
        items.append(OpenItem(f"{_plural(to_match, 'bank line')} to match"))
    if snap.unbilled_hours:
        hours = f"{snap.unbilled_hours.normalize():f}".replace(".", ",")
        items.append(OpenItem(f"{hours} unbilled hours"))
    missing = [
        label
        for label, value in (("KvK number", company.kvk_number), ("VAT number", company.vat_number))
        if not value
    ]
    if missing:
        items.append(OpenItem(f"Add {' and '.join(missing)} (required on invoices)", "warning"))
    return items
