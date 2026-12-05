"""Draft annual accounts: balance sheet and profit and loss with last year's figures.

The figures come straight from the ledger. Closing entries are left out, so
the statements look the same before and after the year is closed: the
year's result shows as its own equity line instead of inside other
reserves. Results of earlier years that were never closed show as
"undistributed results of earlier years", so the balance sheet always
balances.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from ledgerax.books.models import FiscalYear, JournalEntry, JournalLine, LedgerAccount
from ledgerax.books.year_end import PNL_TYPES, year_bounds
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company

T = LedgerAccount.Type


@dataclass
class Row:
    """One line of a statement.

    Attributes:
        code: Account code, or empty for a computed line.
        label: Text shown.
        current: Amount this year, in the statement's natural sign.
        prior: Amount last year.
    """

    code: str
    label: str
    current: Decimal = ZERO
    prior: Decimal = ZERO


@dataclass
class Section:
    """A titled group of rows with a total.

    Attributes:
        title: E.g. "Current assets".
        rows: The lines, by account code.
    """

    title: str
    rows: list[Row] = field(default_factory=list)

    @property
    def current(self) -> Decimal:
        """Total this year."""
        return sum((r.current for r in self.rows), ZERO)

    @property
    def prior(self) -> Decimal:
        """Total last year."""
        return sum((r.prior for r in self.rows), ZERO)


@dataclass
class AnnualAccounts:
    """The draft statements of one financial year.

    Attributes:
        company: The company.
        fiscal_year: The year.
        prior_end: Last day of the comparative year.
        assets: Asset sections.
        equity: Equity section.
        liabilities: Liability sections.
        income: Profit-and-loss sections, each with its sign (+1 income,
            -1 cost), in statement order.
        has_prior: True if the comparative year has any postings.
    """

    company: Company
    fiscal_year: FiscalYear
    prior_end: dt.date
    assets: list[Section]
    equity: Section
    liabilities: list[Section]
    income: list[tuple[Section, int]]
    has_prior: bool

    @property
    def total_assets(self) -> tuple[Decimal, Decimal]:
        """Total assets, this year and last."""
        return (
            sum((s.current for s in self.assets), ZERO),
            sum((s.prior for s in self.assets), ZERO),
        )

    @property
    def total_equity_liabilities(self) -> tuple[Decimal, Decimal]:
        """Equity plus liabilities, this year and last."""
        secs = [self.equity, *self.liabilities]
        return (sum((s.current for s in secs), ZERO), sum((s.prior for s in secs), ZERO))

    def _signed(self, upto: str | None) -> tuple[Decimal, Decimal]:
        """Add up income sections, optionally up to and including one title.

        Args:
            upto: Last section title to include; None for all.

        Returns:
            This year and last year.
        """
        cur = pri = ZERO
        for sec, sign in self.income:
            cur += sign * sec.current
            pri += sign * sec.prior
            if sec.title == upto:
                break
        return cur, pri

    @property
    def result_before_tax(self) -> tuple[Decimal, Decimal]:
        """Profit before corporate income tax, this year and last."""
        return self._signed(INCOME_BEFORE_TAX)

    @property
    def net_result(self) -> tuple[Decimal, Decimal]:
        """Profit after tax, this year and last."""
        return self._signed(None)


INCOME_BEFORE_TAX = "Financial income and expenses"


def _balances(company: Company, end: dt.date, start: dt.date | None) -> dict[int, Decimal]:
    """Debit-minus-credit per account, leaving out the closing entry of the year.

    Balance-sheet accounts are taken from the beginning up to ``end``; the
    year's own closing entry (dated on ``end``) is ignored. Profit-and-loss
    accounts are taken from ``start`` to ``end``, also without closing
    entries.

    Args:
        company: The company.
        end: Balance sheet date.
        start: First day of the year, for the profit and loss.

    Returns:
        ``{ledger_account_id: balance}``.
    """
    lines = JournalLine.objects.filter(entry__company=company, entry__date__lte=end).exclude(
        Q(entry__source=JournalEntry.Source.CLOSING) & Q(entry__date=end)
    )
    bs = lines.exclude(ledger_account__type__in=PNL_TYPES)
    pnl = lines.filter(ledger_account__type__in=PNL_TYPES).exclude(
        entry__source=JournalEntry.Source.CLOSING
    )
    if start:
        pnl = pnl.filter(entry__date__gte=start)
    out: dict[int, Decimal] = {}
    for qs in (bs, pnl):
        for r in qs.values("ledger_account").annotate(
            d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO)
        ):
            out[r["ledger_account"]] = r["d"] - r["c"]
    return out


def _earlier_open_results(company: Company, before: dt.date) -> Decimal:
    """Profit of earlier years still on profit-and-loss accounts (years never closed).

    Args:
        company: The company.
        before: First day of the year being reported.

    Returns:
        Credit-positive amount (profit positive).
    """
    agg = JournalLine.objects.filter(
        entry__company=company, entry__date__lt=before, ledger_account__type__in=PNL_TYPES
    ).aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    return agg["c"] - agg["d"]


def _asset_section(account: LedgerAccount) -> str:
    """Balance sheet heading for an asset account.

    Args:
        account: An asset account.

    Returns:
        The section title.
    """
    if account.code < "1000":
        return "Fixed assets"
    if account.system_key in {"cash", "bank"} or "1000" <= account.code < "1300":
        return "Cash and bank"
    return "Receivables and other current assets"


def _income_section(account: LedgerAccount) -> str:
    """Profit and loss heading for a revenue or expense account.

    Args:
        account: A revenue or expense account.

    Returns:
        The section title.
    """
    if account.system_key == "vpb_expense":
        return "Corporate income tax"
    if account.system_key == "participation_income":
        return "Income from participations"
    if account.code >= "9000":
        return INCOME_BEFORE_TAX
    if account.type == T.REVENUE:
        return "Revenue"
    if account.code.startswith("7"):
        return "Cost of sales"
    if account.code.startswith("40"):
        return "Personnel costs"
    return "Other operating expenses"


#: Profit and loss sections in order, with their sign in the result.
INCOME_ORDER: tuple[tuple[str, int], ...] = (
    ("Revenue", 1),
    ("Cost of sales", -1),
    ("Personnel costs", -1),
    ("Other operating expenses", -1),
    ("Income from participations", 1),
    (INCOME_BEFORE_TAX, 1),
    ("Corporate income tax", -1),
)
ASSET_ORDER = ("Fixed assets", "Receivables and other current assets", "Cash and bank")


def build(fy: FiscalYear) -> AnnualAccounts:
    """Build the draft annual accounts of a financial year with comparatives.

    Args:
        fy: The financial year.

    Returns:
        The statements.
    """
    company = fy.company
    prior_start, prior_end = year_bounds(company, fy.year - 1)
    cur = _balances(company, fy.end, fy.start)
    pri = _balances(company, prior_end, prior_start)
    accounts = LedgerAccount.objects.in_bulk(list(set(cur) | set(pri)))
    assets = {t: Section(t) for t in ASSET_ORDER}
    liabilities = Section("Current liabilities")
    equity = Section("Equity")
    income = {t: Section(t) for t, _ in INCOME_ORDER}
    for pk in sorted(accounts, key=lambda k: accounts[k].code):
        acc = accounts[pk]
        c, p = cur.get(pk, ZERO), pri.get(pk, ZERO)
        if not c and not p:
            continue
        row = Row(acc.code, acc.name, c, p)
        if acc.type == T.ASSET:
            assets[_asset_section(acc)].rows.append(row)
        elif acc.type in (T.LIABILITY, T.EQUITY):
            row.current, row.prior = -c, -p
            (equity if acc.type == T.EQUITY else liabilities).rows.append(row)
        else:
            sec = _income_section(acc)
            sign = dict(INCOME_ORDER)[sec]
            # Income sections credit-positive, cost sections debit-positive.
            row.current, row.prior = (-c, -p) if sign > 0 else (c, p)
            income[sec].rows.append(row)
    result = AnnualAccounts(
        company=company,
        fiscal_year=fy,
        prior_end=prior_end,
        assets=[s for s in assets.values() if s.rows],
        equity=equity,
        liabilities=[liabilities] if liabilities.rows else [],
        income=[(income[t], sign) for t, sign in INCOME_ORDER if income[t].rows],
        has_prior=bool(pri),
    )
    earlier = (
        _earlier_open_results(company, fy.start),
        _earlier_open_results(company, prior_start),
    )
    if any(earlier):
        equity.rows.append(Row("", "Undistributed results of earlier years", *earlier))
    net = result.net_result
    equity.rows.append(Row("", "Result for the year", *net))
    return result
