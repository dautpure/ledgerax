"""Read-only figures from the ledger: balances, trial balance, VAT per box.

Everything here is computed from posted journal lines, so reports can never
disagree with the books.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import QuerySet, Sum
from django.db.models.functions import Coalesce

from ledgerax.books.models import JournalLine, LedgerAccount, VatCorrection, VatPeriod
from ledgerax.books.vat import RULES
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company

_SUM_ZERO = Coalesce(Sum("debit"), ZERO), Coalesce(Sum("credit"), ZERO)


@dataclass(frozen=True)
class BalanceRow:
    """Debit and credit totals of one account.

    Attributes:
        account: The ledger account.
        debit: Total debits.
        credit: Total credits.
    """

    account: LedgerAccount
    debit: Decimal
    credit: Decimal

    @property
    def balance(self) -> Decimal:
        """Debit minus credit (positive = debit balance)."""
        return self.debit - self.credit

    @property
    def natural_balance(self) -> Decimal:
        """Balance in the account's normal direction (credit for revenue and liabilities)."""
        return self.balance if self.account.is_debit_normal else -self.balance


def _lines(
    company: Company, start: dt.date | None = None, end: dt.date | None = None
) -> QuerySet[JournalLine]:
    """Return the company's journal lines, optionally within a date range.

    Args:
        company: The company.
        start: First date included.
        end: Last date included.

    Returns:
        A queryset of lines.
    """
    qs = JournalLine.objects.filter(entry__company=company)
    if start:
        qs = qs.filter(entry__date__gte=start)
    if end:
        qs = qs.filter(entry__date__lte=end)
    return qs


def trial_balance(
    company: Company, start: dt.date | None = None, end: dt.date | None = None
) -> list[BalanceRow]:
    """Debit and credit totals per account with any postings in the range.

    Args:
        company: The company.
        start: First date included (None = from the beginning).
        end: Last date included (None = up to today and beyond).

    Returns:
        Rows ordered by account code; the debit and credit columns add up to
        the same total because every entry balances.
    """
    totals = {
        row["ledger_account"]: (row["d"], row["c"])
        for row in _lines(company, start, end)
        .values("ledger_account")
        .annotate(d=_SUM_ZERO[0], c=_SUM_ZERO[1])
    }
    accounts = LedgerAccount.objects.filter(company=company, pk__in=totals).order_by("code")
    return [BalanceRow(a, *totals[a.pk]) for a in accounts]


def balance(company: Company, system_key: str, end: dt.date | None = None) -> Decimal:
    """Debit-minus-credit balance of a system account.

    Args:
        company: The company.
        system_key: E.g. ``bank`` or ``receivables``.
        end: Balance at the end of this date (None = all postings).

    Returns:
        The balance; zero when the account has no postings.
    """
    agg = (
        _lines(company, end=end)
        .filter(ledger_account__system_key=system_key)
        .aggregate(d=_SUM_ZERO[0], c=_SUM_ZERO[1])
    )
    return agg["d"] - agg["c"]


def balance_of(account: LedgerAccount, end: dt.date | None = None) -> Decimal:
    """Debit-minus-credit balance of one ledger account.

    Args:
        account: The account.
        end: Balance at the end of this date (None = all postings).

    Returns:
        The balance; zero when the account has no postings.
    """
    qs = JournalLine.objects.filter(ledger_account=account)
    if end:
        qs = qs.filter(entry__date__lte=end)
    agg = qs.aggregate(d=_SUM_ZERO[0], c=_SUM_ZERO[1])
    return agg["d"] - agg["c"]


def account_ledger(
    account: LedgerAccount, start: dt.date | None = None, end: dt.date | None = None
) -> tuple[Decimal, list[tuple[JournalLine, Decimal]]]:
    """Lines of one account with a running balance (a grootboekkaart).

    Args:
        account: The ledger account.
        start: First date shown; earlier postings form the opening balance.
        end: Last date shown.

    Returns:
        ``(opening_balance, [(line, running_balance), ...])`` with balances
        as debit minus credit.
    """
    base = JournalLine.objects.filter(ledger_account=account)
    opening = ZERO
    if start:
        agg = base.filter(entry__date__lt=start).aggregate(d=_SUM_ZERO[0], c=_SUM_ZERO[1])
        opening = agg["d"] - agg["c"]
        base = base.filter(entry__date__gte=start)
    if end:
        base = base.filter(entry__date__lte=end)
    running = opening
    rows = []
    for line in base.select_related("entry", "contact").order_by("entry__date", "entry_id", "id"):
        running += line.debit - line.credit
        rows.append((line, running))
    return opening, rows


@dataclass(frozen=True)
class VatBox:
    """One box (rubriek) of the Dutch VAT return.

    Attributes:
        box: Box number, e.g. ``1a``.
        label: What the box holds.
        turnover: Net amount of supplies or purchases.
        vat: VAT amount.
    """

    box: str
    label: str
    turnover: Decimal
    vat: Decimal


BOX_LABELS = {
    "1a": "Supplies taxed at the high rate",
    "1b": "Supplies taxed at the low rate",
    "1c": "Supplies taxed at other rates (except 0%)",
    "1d": "Private use (privégebruik)",
    "1e": "Supplies taxed at 0% or reverse-charged",
    "2a": "Domestic supplies reverse-charged to you",
    "3a": "Supplies to countries outside the EU",
    "3b": "Supplies to EU countries (ICP)",
    "4a": "Services from outside the EU",
    "4b": "Supplies and services from EU countries",
    "5b": "Input VAT (voorbelasting)",
}


def vat_lines(period: VatPeriod) -> QuerySet[JournalLine]:
    """The VAT-coded lines a quarter's return adds up.

    Postings that go into a separate supplementary return (suppletie) are left
    out: they are declared there, not here.

    Args:
        period: The VAT quarter.

    Returns:
        A queryset of lines.
    """
    return (
        JournalLine.objects.filter(entry__vat_period=period)
        .exclude(vat_code="")
        .exclude(entry__vat_correction_link__correction__route=VatCorrection.Route.SUPPLETIE)
    )


def vat_totals(
    lines: QuerySet[JournalLine],
) -> tuple[dict[str, Decimal], dict[str, Decimal], Decimal]:
    """Add up VAT-coded lines per return box.

    Args:
        lines: Journal lines with a VAT code.

    Returns:
        ``(turnover per box, VAT per box, input VAT)`` in cents.
    """
    rows = lines.values("vat_code", "ledger_account__system_key", "ledger_account__type").annotate(
        d=_SUM_ZERO[0], c=_SUM_ZERO[1]
    )
    turnover: dict[str, Decimal] = {}
    vat: dict[str, Decimal] = {}
    input_vat = ZERO
    for row in rows:
        r = RULES[row["vat_code"]]
        key, typ = row["ledger_account__system_key"], row["ledger_account__type"]
        amount = row["c"] - row["d"]  # credit-positive
        if key == "vat_input":
            input_vat += row["d"] - row["c"]
        elif key in {"vat_high", "vat_low", "vat_other", "vat_reverse"}:
            vat[r.box] = vat.get(r.box, ZERO) + amount
        elif typ in {LedgerAccount.Type.REVENUE, LedgerAccount.Type.EXPENSE} and r.box:
            sign = 1 if r.side == "sales" else -1
            if r.box != "5b":
                turnover[r.box] = turnover.get(r.box, ZERO) + sign * amount
    return turnover, vat, input_vat


def vat_summary(period: VatPeriod) -> tuple[list[VatBox], Decimal]:
    """Add up a VAT period's turnover and VAT per return box.

    Turnover comes from revenue and cost lines; VAT from lines on the VAT
    accounts. Reverse-charge purchases count their VAT both as payable (2a,
    4a, 4b) and as deductible input VAT (5b).

    Args:
        period: The VAT quarter.

    Returns:
        ``(boxes, payable)``: boxes with any amount, in return order, and the
        VAT to pay (negative = refund).
    """
    turnover, vat, input_vat = vat_totals(vat_lines(period))
    boxes = [
        VatBox(b, BOX_LABELS[b], turnover.get(b, ZERO), vat.get(b, ZERO))
        for b in ("1a", "1b", "1c", "1d", "1e", "2a", "3a", "3b", "4a", "4b")
        if turnover.get(b) or vat.get(b)
    ]
    if input_vat:
        boxes.append(VatBox("5b", BOX_LABELS["5b"], ZERO, input_vat))
    payable = sum((b.vat for b in boxes if b.box != "5b"), ZERO) - input_vat
    return boxes, payable
