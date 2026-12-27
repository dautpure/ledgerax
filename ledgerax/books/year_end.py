"""Year-end close: financial years, the closing entry and the year lock.

Closing a year books every profit-and-loss account's balance for the year
into other reserves (account 0600, ``retained_earnings``) with one closing
entry dated on the last day of the year, then marks the year closed. A sole
proprietorship or partnership has no reserves: its result, and the year's
private withdrawals and deposits, go to the owner's capital (0700,
``owner_capital``). From
then on :func:`ledgerax.books.posting.post_entry` and a database trigger
refuse entries dated in it. Reopening reverses the closing entry; it is
refused once the shareholders have adopted the annual accounts.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Min, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ledgerax.books.chart import system_account
from ledgerax.books.models import (
    FiscalYear,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    VatCorrection,
    VatPeriod,
)
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Account types that make up the profit and loss account.
PNL_TYPES = (LedgerAccount.Type.REVENUE, LedgerAccount.Type.EXPENSE)
#: Private accounts of a sole proprietor, emptied into the capital each year.
PRIVATE_KEYS = ("private_withdrawals", "private_deposits")


def is_owner_business(company: Company) -> bool:
    """Tell whether the owners are taxed on the profit (eenmanszaak or VOF).

    Args:
        company: The company.

    Returns:
        True for a sole proprietorship or a partnership.
    """
    from ledgerax.books.chart import OWNER_FORMS

    return company.legal_form in OWNER_FORMS


def equity_target(company: Company) -> LedgerAccount:
    """The equity account that receives the year's result when closing.

    Args:
        company: The company.

    Returns:
        Owner's capital (0700) for a sole proprietorship or partnership,
        other reserves (0600) for every other form.
    """
    key = "owner_capital" if is_owner_business(company) else "retained_earnings"
    return system_account(company, key)


def _private_lines(company: Company, start: dt.date, end: dt.date) -> dict[int, Decimal]:
    """Debit-minus-credit of the private accounts in a year, without closing entries.

    Args:
        company: The company.
        start: First date.
        end: Last date.

    Returns:
        ``{ledger_account_id: balance}`` for private accounts with a balance.
    """
    if not is_owner_business(company):
        return {}
    rows = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__date__gte=start,
            entry__date__lte=end,
            ledger_account__system_key__in=PRIVATE_KEYS,
        )
        .exclude(entry__source=JournalEntry.Source.CLOSING)
        .values("ledger_account")
        .annotate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return {r["ledger_account"]: r["d"] - r["c"] for r in rows if r["d"] != r["c"]}


def add_months(day: dt.date, months: int) -> dt.date:
    """Move a date by whole months, keeping month-ends at the end of the month.

    Args:
        day: Starting date.
        months: Months to add (may be negative).

    Returns:
        The date ``months`` later; the 31st becomes the last day of a
        shorter month.
    """
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    nxt = dt.date(year + (month == 12), month % 12 + 1, 1)
    last = (nxt - dt.timedelta(days=1)).day
    return dt.date(year, month, min(day.day, last))


def year_bounds(company: Company, year: int) -> tuple[dt.date, dt.date]:
    """First and last day of a company's financial year.

    Args:
        company: The company (its ``fiscal_year_start_month`` decides).
        year: Calendar year the financial year starts in.

    Returns:
        ``(start, end)``.
    """
    start = dt.date(year, company.fiscal_year_start_month or 1, 1)
    return start, add_months(start, 12) - dt.timedelta(days=1)


def year_of(company: Company, day: dt.date) -> int:
    """The financial year (by its start year) that contains a date.

    Args:
        company: The company.
        day: Any date.

    Returns:
        The start year of the financial year.
    """
    month = company.fiscal_year_start_month or 1
    return day.year if day.month >= month else day.year - 1


def fiscal_year(company: Company, year: int) -> FiscalYear:
    """Return a financial year, creating its row on first use.

    Callers on GET screens wrap this in
    :func:`ledgerax.tenancy.impersonation.system_setup`.

    Args:
        company: The company.
        year: Start year.

    Returns:
        The financial year.
    """
    start, end = year_bounds(company, year)
    fy, _ = FiscalYear.objects.get_or_create(
        company=company,
        year=year,
        defaults={"account_id": company.account_id, "start": start, "end": end},
    )
    return fy


def fiscal_years(company: Company, today: dt.date | None = None) -> list[FiscalYear]:
    """Every financial year from the first posting up to the current one, newest first.

    Args:
        company: The company.
        today: Reference date (defaults to today).

    Returns:
        The years, created where missing.
    """
    today = today or dt.date.today()
    first = JournalEntry.objects.filter(company=company).aggregate(d=Min("date"))["d"]
    current = year_of(company, today)
    oldest = year_of(company, first) if first else current
    stored = FiscalYear.objects.filter(company=company).aggregate(y=Min("year"))["y"]
    if stored is not None:
        oldest = min(oldest, stored)
    return [fiscal_year(company, y) for y in range(current, oldest - 1, -1)]


def _pnl_lines(company: Company, start: dt.date, end: dt.date) -> dict[int, Decimal]:
    """Debit-minus-credit per profit-and-loss account in a date range, without closing entries.

    Args:
        company: The company.
        start: First date.
        end: Last date.

    Returns:
        ``{ledger_account_id: balance}`` for accounts with a non-zero balance.
    """
    rows = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__date__gte=start,
            entry__date__lte=end,
            ledger_account__type__in=PNL_TYPES,
        )
        .exclude(entry__source=JournalEntry.Source.CLOSING)
        .values("ledger_account")
        .annotate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return {r["ledger_account"]: r["d"] - r["c"] for r in rows if r["d"] != r["c"]}


def net_result(company: Company, start: dt.date, end: dt.date) -> Decimal:
    """Profit (positive) or loss (negative) over a period, before any closing entry.

    Args:
        company: The company.
        start: First date.
        end: Last date.

    Returns:
        Revenue minus expenses, Vpb included.
    """
    return -sum(_pnl_lines(company, start, end).values(), ZERO)


def open_vat_quarters(fy: FiscalYear) -> list[VatPeriod]:
    """VAT quarters inside a year that have VAT postings but no final return yet.

    Postings that go into a suppletie don't wait for a quarterly return.

    Args:
        fy: The financial year.

    Returns:
        The quarters, oldest first.
    """
    entries = JournalEntry.objects.filter(
        company=fy.company,
        date__gte=fy.start,
        date__lte=fy.end,
        lines__vat_code__gt="",
    ).exclude(vat_correction_link__correction__route=VatCorrection.Route.SUPPLETIE)
    return list(
        VatPeriod.objects.filter(
            company=fy.company, status=VatPeriod.Status.OPEN, pk__in=entries.values("vat_period")
        ).order_by("year", "quarter")
    )


def close_blockers(fy: FiscalYear, today: dt.date | None = None) -> list[str]:
    """Reasons a year can't be closed yet, in plain words.

    Args:
        fy: The financial year.
        today: Reference date (defaults to today).

    Returns:
        An empty list when the year may be closed.
    """
    today = today or dt.date.today()
    reasons: list[str] = []
    if fy.is_closed:
        return [f"{fy} is already closed."]
    if fy.end >= today:
        reasons.append(f"{fy} runs until {fy.end:%d-%m-%Y}; close it after it ends.")
    earlier = (
        FiscalYear.objects.filter(company=fy.company, year__lt=fy.year, status="open")
        .order_by("year")
        .first()
    )
    if (
        earlier
        and JournalEntry.objects.filter(
            company=fy.company, date__gte=earlier.start, date__lte=earlier.end
        ).exists()
    ):
        reasons.append(f"Close {earlier} first: years are closed in order.")
    quarters = open_vat_quarters(fy)
    if quarters:
        names = ", ".join(str(q) for q in quarters)
        reasons.append(f"Finalise the VAT return for {names} first.")
    return reasons


def close_year(fy: FiscalYear, user: User | None = None) -> FiscalYear:
    """Book the year's result into equity and lock the year.

    A BV's result goes to other reserves (0600). For a sole proprietorship
    or partnership the result and the private accounts go to the owner's
    capital (0700), so each year starts with empty private accounts.

    Args:
        fy: An open year that has ended.
        user: Who closes it.

    Returns:
        The closed year.

    Raises:
        PostingError: If :func:`close_blockers` finds a reason not to close.
    """
    reasons = close_blockers(fy)
    if reasons:
        raise PostingError(" ".join(reasons))
    company = fy.company
    with transaction.atomic():
        balances = _pnl_lines(company, fy.start, fy.end)
        private = _private_lines(company, fy.start, fy.end)
        entry = None
        if balances or private:
            target = equity_target(company)
            accounts = LedgerAccount.objects.in_bulk(list(balances) + list(private))
            lines = [
                Line(account=accounts[pk], debit=-bal, description=f"Close to {target.name}")
                for pk, bal in sorted(
                    {**balances, **private}.items(), key=lambda kv: accounts[kv[0]].code
                )
            ]
            result = -sum(balances.values(), ZERO)
            if result:
                lines.append(
                    Line(
                        account=target,
                        credit=result,
                        description="Result for the year" if result >= 0 else "Loss for the year",
                    )
                )
            net_private = -sum(private.values(), ZERO)
            if net_private:
                lines.append(
                    Line(account=target, credit=net_private, description="Private account")
                )
            entry = post_entry(
                company,
                fy.end,
                f"Year-end closing {fy}: result to {target.name}",
                lines,
                source=JournalEntry.Source.CLOSING,
                reference=str(fy),
                user=user,
            )
        fy.closing_entry = entry
        fy.status = FiscalYear.Status.CLOSED
        fy.closed_at = timezone.now()
        fy.closed_by = user
        fy.save(update_fields=["closing_entry", "status", "closed_at", "closed_by"])
        audit.record("year.close", obj=fy, summary=f"Closed {fy} of {company}")
    return fy


def reopen_year(fy: FiscalYear, user: User | None = None) -> FiscalYear:
    """Unlock a closed year and reverse its closing entry.

    Args:
        fy: A closed year whose accounts were not adopted yet.
        user: Who reopens it.

    Returns:
        The open year.

    Raises:
        PostingError: If the year is open, its accounts were adopted, or a
            later year is still closed.
    """
    if not fy.is_closed:
        raise PostingError(f"{fy} is not closed.")
    if fy.adopted_on:
        raise PostingError(
            f"The annual accounts for {fy} were adopted on {fy.adopted_on:%d-%m-%Y}; "
            "corrections go in the next year."
        )
    if FiscalYear.objects.filter(company=fy.company, year__gt=fy.year, status="closed").exists():
        raise PostingError("Reopen the later years first.")
    with transaction.atomic():
        fy.status = FiscalYear.Status.OPEN
        entry, fy.closing_entry = fy.closing_entry, None
        fy.closed_at, fy.closed_by = None, None
        fy.save(update_fields=["status", "closing_entry", "closed_at", "closed_by"])
        if entry is not None:
            reverse_entry(entry, user=user, description=f"Reopen {fy}: reverse year-end closing")
        audit.record("year.reopen", obj=fy, summary=f"Reopened {fy} of {fy.company}")
    return fy


def record_filing(
    fy: FiscalYear, *, adopted_on: dt.date | None, kvk_filed_on: dt.date | None
) -> FiscalYear:
    """Record when the annual accounts were adopted and filed with the KvK.

    Args:
        fy: A closed year.
        adopted_on: Adoption date by the shareholders, or None.
        kvk_filed_on: Filing date at the KvK, or None.

    Returns:
        The updated year.

    Raises:
        PostingError: If the year is still open, filing comes without
            adoption, or a date lies before the year ended.
    """
    if not fy.is_closed and (adopted_on or kvk_filed_on):
        raise PostingError(f"Close {fy} before recording the adoption.")
    if kvk_filed_on and not adopted_on:
        raise PostingError("The accounts are filed with the KvK after they are adopted.")
    for day in (adopted_on, kvk_filed_on):
        if day and day <= fy.end:
            raise PostingError(f"Dates must be after the year ended ({fy.end:%d-%m-%Y}).")
    if adopted_on and kvk_filed_on and kvk_filed_on < adopted_on:
        raise PostingError("The KvK filing date can't be before the adoption date.")
    fy.adopted_on, fy.kvk_filed_on = adopted_on, kvk_filed_on
    fy.save(update_fields=["adopted_on", "kvk_filed_on"])
    return fy
