"""Post balanced journal entries. The only way modules write to the ledger.

:func:`post_entry` checks everything the database also checks (so users get
a readable error instead of a database exception), assigns the entry number
and VAT period, and writes the entry with its lines in one transaction.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import connection, transaction

from ledgerax.books.models import (
    FiscalYear,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    VatPeriod,
)
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.crm.models import Contact
    from ledgerax.users.models import User


class PostingError(ValueError):
    """The entry can't be posted: unbalanced, empty, closed period or bad account."""


@dataclass
class Line:
    """A line to post. Give either ``debit`` or ``credit``.

    Attributes:
        account: Ledger account to post to.
        debit: Debit amount.
        credit: Credit amount.
        description: Optional line text.
        vat_code: VAT code for turnover, cost and VAT lines.
        contact: Customer or supplier (receivable and payable lines).
    """

    account: LedgerAccount
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str = ""
    vat_code: str = ""
    contact: Contact | None = field(default=None)


def next_number(company: Company, key: str) -> int:
    """Hand out the next number of a gap-free series.

    The counter row stays locked until the surrounding transaction ends, so
    two users can never get the same number, and a rolled-back transaction
    gives its number back.

    Args:
        company: Owner of the series.
        key: Series name, e.g. ``invoice-2026``.

    Returns:
        The next number, starting at 1.
    """
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO books_numbersequence (account_id, company_id, key, last)"
            " VALUES (%s, %s, %s, 1)"
            " ON CONFLICT (company_id, key)"
            " DO UPDATE SET last = books_numbersequence.last + 1"
            " RETURNING last",
            [company.account_id, company.pk, key],
        )
        row = cur.fetchone()
    return int(row[0])


def period_for(company: Company, date: dt.date) -> VatPeriod:
    """Return the VAT quarter containing a date, creating it if needed.

    Args:
        company: The company.
        date: Any date.

    Returns:
        The VAT period.
    """
    quarter = (date.month - 1) // 3 + 1
    period, _ = VatPeriod.objects.get_or_create(
        company=company,
        year=date.year,
        quarter=quarter,
        defaults={"account_id": company.account_id},
    )
    return period


def next_open_period(company: Company, period: VatPeriod) -> VatPeriod:
    """Return the first open VAT quarter after a finalised one, creating it if needed.

    VAT on documents dated in a quarter whose return is already final is
    reported in this quarter instead. The Belastingdienst accepts that for
    corrections of up to EUR 1,000 VAT; larger ones need a supplementary
    return (suppletie), which the VAT return screen points out.

    Args:
        company: The company.
        period: A finalised or filed quarter.

    Returns:
        The next open quarter.
    """
    year, quarter = period.year, period.quarter
    while True:
        year, quarter = (year + 1, 1) if quarter == 4 else (year, quarter + 1)
        nxt = period_for(company, dt.date(year, 3 * quarter - 2, 1))
        if nxt.is_open:
            return nxt


def _check(company: Company, lines: list[Line]) -> list[Line]:
    """Validate and normalise lines before posting.

    Args:
        company: The company being posted to.
        lines: The proposed lines.

    Returns:
        The lines with amounts rounded to cents and zero lines dropped.

    Raises:
        PostingError: If the lines can't form a valid entry.
    """
    clean: list[Line] = []
    for line in lines:
        line.debit, line.credit = money(line.debit), money(line.credit)
        if line.debit < 0 or line.credit < 0:
            # A negative debit is a credit: flip it rather than refuse it.
            line.debit, line.credit = (
                max(line.debit, ZERO) + max(-line.credit, ZERO),
                max(line.credit, ZERO) + max(-line.debit, ZERO),
            )
        if line.debit and line.credit:
            net = line.debit - line.credit
            line.debit, line.credit = max(net, ZERO), max(-net, ZERO)
        if not line.debit and not line.credit:
            continue
        if line.account.company_id != company.pk:
            raise PostingError(f"Account {line.account} belongs to another company.")
        if not line.account.is_active:
            raise PostingError(f"Account {line.account} is inactive.")
        clean.append(line)
    if len(clean) < 2:
        raise PostingError("An entry needs at least two lines with an amount.")
    debit = sum((ln.debit for ln in clean), ZERO)
    credit = sum((ln.credit for ln in clean), ZERO)
    if debit != credit:
        raise PostingError(f"Debits ({debit}) and credits ({credit}) must be equal.")
    return clean


def post_entry(
    company: Company,
    date: dt.date,
    description: str,
    lines: list[Line],
    *,
    source: str = JournalEntry.Source.MANUAL,
    reference: str = "",
    user: User | None = None,
    reversal_of: JournalEntry | None = None,
) -> JournalEntry:
    """Post a balanced journal entry.

    Args:
        company: Whose books.
        date: Booking date, which decides the VAT period.
        description: What happened.
        lines: Two or more lines whose debits equal their credits.
        source: Module creating the entry.
        reference: Source document number.
        user: Who posts it.
        reversal_of: Entry this one cancels.

    Returns:
        The saved entry.

    Raises:
        PostingError: If the lines don't balance, an account is wrong or the
            date falls in a closed financial year.

    Entries with VAT lines dated in a quarter whose VAT return is final are
    linked to the next open quarter (see :func:`next_open_period`); entries
    without VAT keep the quarter of their date, because the return only adds
    up VAT-coded lines.
    """
    clean = _check(company, lines)
    closed = FiscalYear.objects.filter(
        company=company, status=FiscalYear.Status.CLOSED, start__lte=date, end__gte=date
    ).first()
    if closed:
        raise PostingError(
            f"{closed} is closed, so nothing can be booked on {date:%d-%m-%Y}. "
            "Date it in an open year, or reopen the year first."
        )
    with transaction.atomic():
        period = period_for(company, date)
        if not period.is_open and any(ln.vat_code for ln in clean):
            # The return for that quarter is final: report the VAT in the
            # first open quarter instead (a late correction).
            period = next_open_period(company, period)
        seq = next_number(company, f"journal-{date.year}")
        entry = JournalEntry.objects.create(
            account_id=company.account_id,
            company=company,
            number=f"JE{date.year}-{seq:04d}",
            date=date,
            description=description[:200],
            source=source,
            reference=reference[:40],
            vat_period=period,
            reversal_of=reversal_of,
            created_by=user,
        )
        JournalLine.objects.bulk_create(
            JournalLine(
                account_id=company.account_id,
                entry=entry,
                ledger_account=ln.account,
                debit=ln.debit,
                credit=ln.credit,
                description=ln.description[:200],
                vat_code=ln.vat_code,
                contact=ln.contact,
            )
            for ln in clean
        )
        audit.record(
            "post",
            obj=entry,
            summary=f"Posted {entry.number}: {entry.description}"[:300],
            changes={"total": str(sum((ln.debit for ln in clean), ZERO)), "source": source},
        )
    return entry


def reverse_entry(
    entry: JournalEntry,
    date: dt.date | None = None,
    *,
    description: str = "",
    user: User | None = None,
) -> JournalEntry:
    """Cancel an entry by posting its mirror image.

    Args:
        entry: The entry to cancel.
        date: Booking date of the reversal; defaults to the original date. If
            that quarter's VAT return is final, the VAT part is reported in
            the next open quarter.
        description: Text for the reversal; defaults to "Reversal of ...".
        user: Who reverses it.

    Returns:
        The reversal entry.

    Raises:
        PostingError: If the entry was already reversed or is itself a reversal.
    """
    if entry.reversal_of_id or JournalEntry.objects.filter(reversal_of=entry).exists():
        raise PostingError(f"{entry.number} was already reversed or is a reversal.")
    if date is None:
        date = entry.date
    lines = [
        Line(
            account=ln.ledger_account,
            debit=ln.credit,
            credit=ln.debit,
            description=ln.description,
            vat_code=ln.vat_code,
            contact=ln.contact,
        )
        for ln in entry.lines.select_related("ledger_account")
    ]
    return post_entry(
        entry.company,
        date,
        description or f"Reversal of {entry.number}: {entry.description}",
        lines,
        source=JournalEntry.Source.REVERSAL,
        reference=entry.reference,
        user=user,
        reversal_of=entry,
    )
