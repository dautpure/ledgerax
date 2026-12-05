"""Dividends: the shareholder register, free reserves, the split and the bookings.

Booking a dividend posts, in the paying company:

* debit other reserves (0600) with the gross dividend;
* credit the group current account (1710) for each group holding's share,
  which is exempt from dividend tax when it holds at least 5%
  (inhoudingsvrijstelling);
* credit dividend payable (1750) with the net amount for other
  shareholders, and dividend tax payable (1810) with the 15% withheld.

Each group holding gets a matching entry in its own books: debit its group
current account, credit income from participations (9100). Undoing reverses
all of them.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, JournalLine, LedgerAccount
from ledgerax.books.posting import Line, PostingError, next_number, post_entry, reverse_entry
from ledgerax.books.year_end import add_months
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.corporate.models import Dividend, DividendShare, Shareholder
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Dutch dividend tax rate.
DIVIDEND_TAX_RATE = Decimal("15.00")


def sync_group_shareholder(company: Company) -> None:
    """Make sure the parent company in the group structure is in the register.

    Creates the row from ``Company.parent`` and ``ownership_percentage``
    (100% when empty), or updates its percentage when the group link
    changed. Rows for holdings that are no longer the parent are left for
    the user to remove.

    Args:
        company: The company whose register is opened.
    """
    parent = company.parent
    if parent is None:
        return
    pct = company.ownership_percentage or Decimal(100)
    row = Shareholder.objects.filter(company=company, holding=parent).first()
    if row is None:
        Shareholder.objects.create(
            account_id=company.account_id,
            company=company,
            holding=parent,
            name=parent.name,
            percentage=pct,
        )
    elif row.percentage != pct:
        row.percentage = pct
        row.save(update_fields=["percentage"])


def register_total(company: Company) -> Decimal:
    """Sum of the percentages in the register.

    Args:
        company: The company.

    Returns:
        The total, which should be 100.
    """
    return Shareholder.objects.filter(company=company).aggregate(
        t=Coalesce(Sum("percentage"), Decimal(0))
    )["t"]


def free_reserves(company: Company, on: dt.date) -> Decimal:
    """Equity above the issued share capital on a date (the balance sheet test).

    Counts other reserves and every result not yet closed, so this year's
    profit to date is included. Statutory reserves are not tracked
    separately.

    Args:
        company: The company.
        on: The date.

    Returns:
        Free reserves (may be negative).
    """
    agg = (
        JournalLine.objects.filter(entry__company=company, entry__date__lte=on)
        .exclude(ledger_account__system_key="share_capital")
        .filter(
            ledger_account__type__in=[
                LedgerAccount.Type.EQUITY,
                LedgerAccount.Type.REVENUE,
                LedgerAccount.Type.EXPENSE,
            ]
        )
        .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return agg["c"] - agg["d"]


def new_number(company: Company, year: int) -> str:
    """Hand out the next dividend number of a year.

    Args:
        company: The company.
        year: Year of the resolution.

    Returns:
        E.g. ``DIV2026-01``.
    """
    return f"DIV{year}-{next_number(company, f'dividend-{year}'):02d}"


def tax_due_date(dividend: Dividend) -> dt.date:
    """Deadline of the dividend tax return: one month after it was made available.

    Args:
        dividend: The dividend.

    Returns:
        The due date.
    """
    return add_months(dividend.payable_date, 1)


def split(dividend: Dividend) -> list[DividendShare]:
    """Work out each shareholder's part (not saved).

    Amounts are rounded to cents; the last shareholder absorbs the rounding
    so the parts add up to the gross dividend.

    Args:
        dividend: The dividend (gross amount and tax rate set).

    Returns:
        Unsaved shares, largest holding first.
    """
    holders = list(Shareholder.objects.filter(company=dividend.company))
    total_pct = sum((h.percentage for h in holders), Decimal(0))
    shares: list[DividendShare] = []
    left = dividend.gross_amount
    for i, h in enumerate(holders):
        if i == len(holders) - 1:
            gross = left
        else:
            gross = money(dividend.gross_amount * h.percentage / total_pct)
        left -= gross
        exempt = h.exempt_from_dividend_tax
        tax = ZERO if exempt else money(gross * dividend.tax_rate / 100)
        shares.append(
            DividendShare(
                account_id=dividend.account_id,
                dividend=dividend,
                shareholder=h,
                percentage=h.percentage,
                gross=gross,
                tax=tax,
                net=gross - tax,
                exempt=exempt,
            )
        )
    return shares


def check(dividend: Dividend) -> list[str]:
    """Reasons a dividend can't be booked yet, in plain words.

    Args:
        dividend: A draft dividend.

    Returns:
        An empty list when it may be booked.
    """
    company = dividend.company
    reasons = []
    total = register_total(company)
    if total != 100:
        reasons.append(
            f"The shareholder register adds up to {total.normalize():f}%; it must be 100%."
        )
    free = free_reserves(company, dividend.decision_date)
    if dividend.gross_amount > free:
        reasons.append(
            f"The free reserves on {dividend.decision_date:%d-%m-%Y} are {free:,.2f}, less "
            "than the dividend."
        )
    if not dividend.liquidity_confirmed:
        reasons.append(
            "The directors must confirm the company can keep paying its debts (uitkeringstoets)."
        )
    return reasons


def book(dividend: Dividend, user: User | None = None) -> Dividend:
    """Book a draft dividend in the company and in each group holding.

    Args:
        dividend: A draft dividend.
        user: Who books it.

    Returns:
        The booked dividend.

    Raises:
        PostingError: If it is already booked, :func:`check` finds a problem,
            or a date falls in a closed year.
    """
    if dividend.is_booked:
        raise PostingError(f"{dividend} is already booked.")
    reasons = check(dividend)
    if reasons:
        raise PostingError(" ".join(reasons))
    company = dividend.company
    with transaction.atomic():
        before = free_reserves(company, dividend.decision_date)
        shares = split(dividend)
        lines = [
            Line(
                account=system_account(company, "retained_earnings"),
                debit=dividend.gross_amount,
                description=f"Dividend {dividend.number}",
            )
        ]
        for s in shares:
            if s.shareholder.holding_id:
                lines.append(
                    Line(
                        account=system_account(company, "group_current"),
                        credit=s.net,
                        description=f"Dividend to {s.shareholder.name}",
                    )
                )
            else:
                lines.append(
                    Line(
                        account=system_account(company, "dividend_payable"),
                        credit=s.net,
                        description=f"Dividend to {s.shareholder.name}",
                    )
                )
            if s.tax:
                lines.append(
                    Line(
                        account=system_account(company, "dividend_tax"),
                        credit=s.tax,
                        description=f"Dividend tax {s.shareholder.name}",
                    )
                )
        entry = post_entry(
            company,
            dividend.decision_date,
            f"Dividend {dividend.number} from the profit of {dividend.fiscal_year}",
            lines,
            source=JournalEntry.Source.DIVIDEND,
            reference=dividend.number,
            user=user,
        )
        for s in shares:
            holding = s.shareholder.holding
            if holding is not None:
                ensure_chart(holding)
                s.holding_entry = post_entry(
                    holding,
                    dividend.decision_date,
                    f"Dividend {dividend.number} from {company.name}",
                    [
                        Line(account=system_account(holding, "group_current"), debit=s.net),
                        Line(
                            account=system_account(holding, "participation_income"),
                            credit=s.gross,
                        ),
                        *(
                            [Line(account=system_account(holding, "vpb_payable"), debit=s.tax)]
                            if s.tax
                            else []
                        ),
                    ],
                    source=JournalEntry.Source.DIVIDEND,
                    reference=dividend.number,
                    user=user,
                )
        DividendShare.objects.filter(dividend=dividend).delete()
        DividendShare.objects.bulk_create(shares)
        dividend.entry = entry
        dividend.status = Dividend.Status.BOOKED
        dividend.distributable = before
        dividend.booked_at = timezone.now()
        dividend.booked_by = user
        dividend.save(update_fields=["entry", "status", "distributable", "booked_at", "booked_by"])
        audit.record(
            "dividend.book",
            obj=dividend,
            summary=f"Booked dividend {dividend.number}: {dividend.gross_amount}",
        )
    return dividend


def undo(dividend: Dividend, user: User | None = None) -> Dividend:
    """Reverse a booked dividend's entries and make it a draft again.

    Args:
        dividend: A booked dividend.
        user: Who undoes it.

    Returns:
        The draft dividend.

    Raises:
        PostingError: If it is not booked or a year involved is closed.
    """
    if not dividend.is_booked or dividend.entry is None:
        raise PostingError(f"{dividend} is not booked.")
    with transaction.atomic():
        entries = [dividend.entry]
        for s in dividend.shares.select_related("holding_entry"):
            if s.holding_entry is not None:
                entries.append(s.holding_entry)
        dividend.shares.all().delete()
        dividend.entry = None
        dividend.status = Dividend.Status.DRAFT
        dividend.distributable = None
        dividend.booked_at, dividend.booked_by = None, None
        dividend.save(update_fields=["entry", "status", "distributable", "booked_at", "booked_by"])
        for e in entries:
            reverse_entry(e, user=user, description=f"Undo dividend {dividend.number}")
        audit.record("dividend.undo", obj=dividend, summary=f"Undid dividend {dividend.number}")
    return dividend
