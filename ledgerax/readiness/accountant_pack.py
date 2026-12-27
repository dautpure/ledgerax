"""The accountant pack: everything an accountant asks for about one year, in one zip file.

* the audit file (XAF), the same file as on the *Audit file* tab;
* the trial balance with opening and closing balances (CSV and PDF);
* the open items at the end of the year: unpaid invoices, unpaid bills and bank
  lines that are not linked (CSV each, and one PDF);
* year-end notes (PDF): the readiness score, VAT returns, VAT corrections and
  private use.

The trial balance covers the same postings as the audit file, so the two always
agree. Open items are worked out for the last day of the year, also when they
were paid later, and compared with the ledger.
"""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db.models import Sum
from django.http import HttpRequest
from django.utils.text import slugify
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Spacer

from ledgerax.bank.models import BankTransaction
from ledgerax.books import audit_file, vat_correction, vat_correction_export
from ledgerax.books.models import FiscalYear, JournalLine, LedgerAccount, VatPeriod
from ledgerax.books.reports import balance
from ledgerax.books.year_end import is_owner_business, net_result
from ledgerax.core.csv_export import csv_bytes
from ledgerax.core.money import ZERO
from ledgerax.core.pdf import (
    BASE,
    BOLD,
    MUTED_STYLE,
    RIGHT_MUTED,
    TITLE,
    amounts,
    build,
    header,
    para,
)
from ledgerax.owner.models import PrivateUse
from ledgerax.owner.private import calculate_private_use
from ledgerax.purchases.models import Bill
from ledgerax.readiness.services import check_year
from ledgerax.sales.models import Invoice
from ledgerax.web.templatetags.ui import eur

_RIGHT = ParagraphStyle("right", parent=BASE, alignment=TA_RIGHT)


def may_download(request: HttpRequest) -> bool:
    """Whether the user may download the pack of the active company.

    Args:
        request: The current request.

    Returns:
        True for owners, customer admins and accountants (also look-only ones);
        never in a "log in as" session, because support has no need for a full
        copy of a customer's books.
    """
    if getattr(request, "login_as", None):
        return False
    return bool(request.tenant.sees_payroll)  # type: ignore[attr-defined]


# --- Trial balance -----------------------------------------------------------


@dataclass(frozen=True)
class TrialRow:
    """One account of the trial balance.

    Attributes:
        account: The ledger account.
        opening: Balance at the start of the year (debit positive).
        debit: Debit postings of the year.
        credit: Credit postings of the year.
    """

    account: LedgerAccount
    opening: Decimal
    debit: Decimal
    credit: Decimal

    @property
    def closing(self) -> Decimal:
        """Balance at the end of the year (debit positive)."""
        return self.opening + self.debit - self.credit


def trial_rows(fy: FiscalYear) -> list[TrialRow]:
    """The trial balance of a year, before the closing entry, like the audit file.

    Args:
        fy: The financial year.

    Returns:
        Every account with an opening balance or postings, by code. The opening
        and closing columns add up to zero, debit equals credit.
    """
    opening = audit_file.opening_balances(fy)
    moved = {
        r["ledger_account"]: (r["d"], r["c"])
        for r in JournalLine.objects.filter(entry__in=audit_file.year_entries(fy).values("pk"))
        .order_by()
        .values("ledger_account")
        .annotate(d=Sum("debit"), c=Sum("credit"))
    }
    accounts = LedgerAccount.objects.filter(company=fy.company, pk__in={*opening, *moved})
    return [
        TrialRow(a, opening.get(a.pk, ZERO), *moved.get(a.pk, (ZERO, ZERO)))
        for a in accounts.order_by("code")
    ]


# --- Open items --------------------------------------------------------------


@dataclass(frozen=True)
class OpenItem:
    """An invoice or bill that was not fully paid on the reference date.

    Attributes:
        name: Customer or supplier.
        number: Invoice number.
        date: Invoice date.
        due: Due date, if any.
        total: The full amount; negative for a credit note.
        open: What was still open.
    """

    name: str
    number: str
    date: dt.date
    due: dt.date | None
    total: Decimal
    open: Decimal


@dataclass(frozen=True)
class OpenItems:
    """Everything open on one date.

    Attributes:
        on: The reference date.
        invoices: Unpaid customer invoices and credit notes.
        bills: Unpaid supplier bills.
        bank_lines: Bank lines not fully linked to a booking, as they are now.
        receivables: Balance of the receivables account on that date.
        payables: Balance of the payables account on that date (credit positive).
    """

    on: dt.date
    invoices: list[OpenItem]
    bills: list[OpenItem]
    bank_lines: list[BankTransaction]
    receivables: Decimal
    payables: Decimal


def _paid(document: Any, total: Decimal, on: dt.date, sign: int) -> Decimal:
    """What was paid on an invoice or bill up to a date.

    Args:
        document: The invoice or bill, with ``bank_matches`` and ``payment_entry``.
        total: Its signed total.
        on: Reference date.
        sign: 1 when a payment is money in (sales), -1 when it is money out.

    Returns:
        The paid part, with the sign of ``total``.
    """
    links = list(document.bank_matches.all())
    if links:
        return sign * sum((m.amount for m in links if m.transaction.date <= on), ZERO)
    entry = document.payment_entry
    return total if entry is not None and entry.date <= on else ZERO


def _open_invoices(fy: FiscalYear, on: dt.date) -> list[OpenItem]:
    """Customer invoices and credit notes that were open on a date.

    Args:
        fy: The financial year.
        on: Reference date.

    Returns:
        The items, oldest first. An invoice that was credited in full by then
        is left out together with its credit notes.
    """
    documents = list(
        Invoice.objects.filter(company=fy.company, issue_date__lte=on)
        .exclude(status=Invoice.Status.DRAFT)
        .select_related("contact", "payment_entry")
        .prefetch_related("bank_matches__transaction")
        .order_by("issue_date", "id")
    )
    credited: dict[int, Decimal] = {}
    for d in documents:
        if d.credited_invoice_id:
            credited[d.credited_invoice_id] = credited.get(d.credited_invoice_id, ZERO) + d.total
    settled = {
        d.pk
        for d in documents
        if d.status == Invoice.Status.CREDITED and credited.get(d.pk, ZERO) >= d.total
    }
    out = []
    for d in documents:
        if d.pk in settled or d.credited_invoice_id in settled:
            continue
        rest = d.signed_total - _paid(d, d.signed_total, on, 1)
        if rest:
            out.append(
                OpenItem(d.contact.name, d.number, d.issue_date, d.due_date, d.signed_total, rest)
            )
    return out


def _open_bills(fy: FiscalYear, on: dt.date) -> list[OpenItem]:
    """Supplier bills that were open on a date.

    Args:
        fy: The financial year.
        on: Reference date.

    Returns:
        The items, oldest first.
    """
    bills = (
        Bill.objects.filter(company=fy.company, bill_date__lte=on)
        .exclude(status=Bill.Status.DRAFT)
        .select_related("contact", "payment_entry")
        .prefetch_related("bank_matches__transaction")
        .order_by("bill_date", "id")
    )
    out = []
    for b in bills:
        rest = b.total - _paid(b, b.total, on, -1)
        if rest:
            out.append(
                OpenItem(
                    b.contact.name, b.supplier_reference, b.bill_date, b.due_date, b.total, rest
                )
            )
    return out


def open_items(fy: FiscalYear, today: dt.date) -> OpenItems:
    """Everything open on the last day of a year, or today while it still runs.

    Args:
        fy: The financial year.
        today: Current date.

    Returns:
        The open items.
    """
    on = min(today, fy.end)
    lines = (
        BankTransaction.objects.filter(company=fy.company, date__lte=on)
        .exclude(status=BankTransaction.Status.MATCHED)
        .select_related("bank_account")
        .order_by("date", "id")
    )
    return OpenItems(
        on,
        _open_invoices(fy, on),
        _open_bills(fy, on),
        list(lines),
        balance(fy.company, "receivables", on),
        -balance(fy.company, "payables", on),
    )


# --- The files ---------------------------------------------------------------


def _day(value: dt.date | None) -> str:
    """A date as day-month-year.

    Args:
        value: The date, if any.

    Returns:
        E.g. ``31-12-2026``, or an empty text.
    """
    return f"{value:%d-%m-%Y}" if value else ""


def _head(fy: FiscalYear, title: str, subtitle: str, today: dt.date) -> list[Any]:
    """The heading of each PDF.

    Args:
        fy: The financial year.
        title: Document title.
        subtitle: Line below it.
        today: Date printed as "made on".

    Returns:
        The flowables.
    """
    company = fy.company
    left = [para(company.name, BOLD)]
    if company.kvk_number:
        left.append(para(f"KvK {company.kvk_number}", MUTED_STYLE))
    right = [
        para(title, TITLE),
        para(subtitle, RIGHT_MUTED),
        para(f"Made on {_day(today)}", RIGHT_MUTED),
    ]
    return [header(left, right), Spacer(1, 6 * mm)]


def trial_csv(rows: list[TrialRow]) -> bytes:
    """The trial balance as a CSV file.

    Args:
        rows: The result of :func:`trial_rows`.

    Returns:
        The file.
    """
    table: list[tuple[object, ...]] = [
        ("Account", "Name", "Type", "Opening balance", "Debit", "Credit", "Closing balance")
    ]
    table += [
        (
            r.account.code,
            r.account.name,
            r.account.get_type_display(),
            r.opening,
            r.debit,
            r.credit,
            r.closing,
        )
        for r in rows
    ]
    return csv_bytes(table)


def trial_pdf(fy: FiscalYear, rows: list[TrialRow], today: dt.date) -> bytes:
    """The trial balance to read or print.

    Args:
        fy: The financial year.
        rows: The result of :func:`trial_rows`.
        today: Current date.

    Returns:
        The PDF bytes.
    """
    table: list[list[Any]] = [["Account", "Opening", "Debit", "Credit", "Closing"]]
    for r in rows:
        name = para(f"{r.account.code} {r.account.name}")
        table.append([name, *(eur(v) for v in (r.opening, r.debit, r.credit, r.closing))])
    totals = (
        sum((r.opening for r in rows), ZERO),
        sum((r.debit for r in rows), ZERO),
        sum((r.credit for r in rows), ZERO),
        sum((r.closing for r in rows), ZERO),
    )
    table.append(["Total", *(eur(v) for v in totals)])
    result = net_result(fy.company, fy.start, fy.end)
    story = [
        *_head(fy, "Trial balance", f"{_day(fy.start)} to {_day(fy.end)}", today),
        para(
            f"{'Profit' if result >= 0 else 'Loss'} of the year: {eur(abs(result))}. "
            "Debit balances are positive, credit balances negative. The year-end closing "
            "entry is left out, as in the audit file.",
            MUTED_STYLE,
        ),
        Spacer(1, 4 * mm),
        amounts(table, [66 * mm, *([26 * mm] * 4)], (len(rows) + 1,)),
    ]
    return build(story, f"Trial balance {fy.year} {fy.company.name}")


def items_csv(items: Iterable[OpenItem], who: str) -> bytes:
    """Unpaid invoices or bills as a CSV file.

    Args:
        items: The open items.
        who: Heading of the name column.

    Returns:
        The file.
    """
    table: list[tuple[object, ...]] = [
        (who, "Invoice number", "Invoice date", "Due date", "Total", "Open")
    ]
    table += [(i.name, i.number, _day(i.date), _day(i.due), i.total, i.open) for i in items]
    return csv_bytes(table)


def bank_csv(lines: Iterable[BankTransaction]) -> bytes:
    """Bank lines that are not linked as a CSV file.

    Args:
        lines: The bank lines.

    Returns:
        The file.
    """
    table: list[tuple[object, ...]] = [
        ("Bank account", "Date", "Name", "Description", "Amount", "Not linked")
    ]
    table += [
        (
            t.bank_account.name,
            _day(t.date),
            t.counterparty_name,
            t.description,
            t.amount,
            t.remaining,
        )
        for t in lines
    ]
    return csv_bytes(table)


def _items_block(title: str, items: list[OpenItem], account: str, ledger: Decimal) -> list[Any]:
    """One table of open items, compared with the ledger.

    Args:
        title: Heading.
        items: The open items.
        account: Name of the ledger account they belong to.
        ledger: Balance of that account.

    Returns:
        The flowables.
    """
    total = sum((i.open for i in items), ZERO)
    table: list[list[Any]] = [["Name", "Number", "Date", "Due", "Open"]]
    table += [
        [para(i.name), para(i.number, _RIGHT), _day(i.date), _day(i.due), eur(i.open)]
        for i in items
    ]
    table.append(["Total", "", "", "", eur(total)])
    if total == ledger:
        check = f"Agrees with {account} in the ledger."
    else:
        check = (
            f"{account} in the ledger is {eur(ledger)}, a difference of {eur(ledger - total)}. "
            "Look for manual entries on that account."
        )
    return [
        para(title, BOLD),
        Spacer(1, 1.5 * mm),
        amounts(table, [62 * mm, 38 * mm, 21 * mm, 21 * mm, 28 * mm], (len(items) + 1,)),
        para(check, MUTED_STYLE),
        Spacer(1, 7 * mm),
    ]


def items_pdf(fy: FiscalYear, items: OpenItems, today: dt.date) -> bytes:
    """The open items to read or print.

    Args:
        fy: The financial year.
        items: The result of :func:`open_items`.
        today: Current date.

    Returns:
        The PDF bytes.
    """
    bank: list[list[Any]] = [["Name and description", "Account", "Date", "Not linked"]]
    bank += [
        [
            para(" · ".join(filter(None, (t.counterparty_name, t.description)))),
            para(t.bank_account.name, _RIGHT),
            _day(t.date),
            eur(t.remaining),
        ]
        for t in items.bank_lines
    ]
    story = [
        *_head(fy, "Open items", f"On {_day(items.on)}", today),
        *_items_block(
            "Unpaid customer invoices", items.invoices, "Accounts receivable", items.receivables
        ),
        *_items_block("Unpaid supplier bills", items.bills, "Accounts payable", items.payables),
        para("Bank lines not linked to a booking", BOLD),
        Spacer(1, 1.5 * mm),
    ]
    if items.bank_lines:
        story.append(amounts(bank, [82 * mm, 38 * mm, 22 * mm, 28 * mm]))
    else:
        story.append(para("None: every bank line up to this date is linked.", MUTED_STYLE))
    return build(story, f"Open items {fy.year} {fy.company.name}")


def year_corrections(fy: FiscalYear) -> list[vat_correction.Case]:
    """VAT corrections of quarters in a year, open and filed.

    Args:
        fy: The financial year.

    Returns:
        The cases, oldest quarter first.
    """
    cases = [
        *vat_correction.open_cases(fy.company),
        *vat_correction.filed_cases(fy.company),
    ]
    found = [c for c in cases if fy.start <= c.period.end and c.period.start <= fy.end]
    return sorted(found, key=lambda c: (c.period.year, c.period.quarter))


def _private_use_block(fy: FiscalYear) -> list[Any]:
    """The private use correction of an eenmanszaak or VOF.

    Args:
        fy: The financial year.

    Returns:
        The flowables; empty for other companies.
    """
    if not is_owner_business(fy.company):
        return []
    story: list[Any] = [Spacer(1, 7 * mm), para("Private use", BOLD), Spacer(1, 1.5 * mm)]
    row = PrivateUse.objects.filter(company=fy.company, year=fy.year).first()
    if row is None:
        return [*story, para("Nothing entered for this year.")]
    calc = calculate_private_use(row)
    table: list[list[Any]] = [
        ["", "Amount"],
        ["Business car, addition to the profit", eur(calc.car_addition)],
        ["Phone and internet", eur(calc.phone)],
        ["Other private use", eur(row.other_private_use)],
        ["VAT on private use of the car (box 1d)", eur(calc.car_vat)],
        ["Total", eur(calc.total)],
    ]
    state = (
        f"Booked: {eur(row.booked_amount)} to the private account."
        if row.entry_id
        else "Not booked yet. These are the figures entered so far."
    )
    return [*story, amounts(table, [130 * mm, 40 * mm], (5,)), para(state, MUTED_STYLE)]


def notes_pdf(fy: FiscalYear, today: dt.date) -> bytes:
    """Year-end notes: readiness score, VAT returns, VAT corrections and private use.

    Args:
        fy: The financial year.
        today: Current date.

    Returns:
        The PDF bytes.
    """
    check = check_year(fy)
    state = (
        f"Closed on {_day(fy.closed_at.date())}." if fy.closed_at else "The year is not closed yet."
    )
    points: list[list[Any]] = [["Point", "State"]]
    points += [
        [para(f"{i.title}. {i.detail}"), "Ready" if i.ready else "Open"] for i in check.items
    ]
    periods = VatPeriod.objects.filter(company=fy.company).order_by("year", "quarter")
    vat: list[list[Any]] = [["Quarter", "State", "To pay"]]
    vat += [
        [str(p), p.get_status_display(), "" if p.payable is None else eur(p.payable)]
        for p in periods
        if fy.start <= p.end and p.start <= fy.end
    ]
    fixes: list[list[Any]] = [["Quarter and state", "Extra VAT"]]
    fixes += [
        [para(f"{c.period}. {vat_correction_export.status_text(c)}"), eur(c.net)]
        for c in year_corrections(fy)
    ]
    story: list[Any] = [
        *_head(fy, "Year-end notes", f"Financial year {fy.year}", today),
        para(state),
        Spacer(1, 5 * mm),
        para(f"Readiness score: {check.ready} of {check.total} ready", BOLD),
        Spacer(1, 1.5 * mm),
        amounts(points, [145 * mm, 25 * mm]),
        Spacer(1, 7 * mm),
        para("VAT returns", BOLD),
        Spacer(1, 1.5 * mm),
        amounts(vat, [60 * mm, 60 * mm, 50 * mm])
        if len(vat) > 1
        else para("No VAT quarters in this year."),
        Spacer(1, 7 * mm),
        para("VAT corrections (suppletie)", BOLD),
        Spacer(1, 1.5 * mm),
        amounts(fixes, [140 * mm, 30 * mm])
        if len(fixes) > 1
        else para("No corrections of quarters in this year."),
        *_private_use_block(fy),
    ]
    return build(story, f"Year-end notes {fy.year} {fy.company.name}")


@dataclass(frozen=True)
class Pack:
    """A finished accountant pack.

    Attributes:
        filename: Suggested file name.
        content: The zip file.
        files: Names of the files in it.
    """

    filename: str
    content: bytes
    files: tuple[str, ...]


def build_pack(fy: FiscalYear, today: dt.date | None = None) -> Pack:
    """Build the accountant pack of one financial year.

    The company's chart of accounts must exist (:func:`ledgerax.books.chart.ensure_chart`).

    Args:
        fy: The financial year. A running year gives the figures so far.
        today: Current date (defaults to today).

    Returns:
        The pack.
    """
    today = today or dt.date.today()
    xaf = audit_file.build(fy, today=today)
    rows = trial_rows(fy)
    items = open_items(fy, today)
    files = {
        f"1-audit-file/{xaf.filename}": xaf.content,
        f"2-trial-balance/trial-balance-{fy.year}.csv": trial_csv(rows),
        f"2-trial-balance/trial-balance-{fy.year}.pdf": trial_pdf(fy, rows, today),
        f"3-open-items/open-items-{fy.year}.pdf": items_pdf(fy, items, today),
        "3-open-items/unpaid-invoices.csv": items_csv(items.invoices, "Customer"),
        "3-open-items/unpaid-bills.csv": items_csv(items.bills, "Supplier"),
        "3-open-items/bank-lines-not-linked.csv": bank_csv(items.bank_lines),
        f"4-year-end-notes/year-end-notes-{fy.year}.pdf": notes_pdf(fy, today),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    slug = slugify(fy.company.name) or "company"
    return Pack(f"accountant-pack-{slug}-{fy.year}.zip", out.getvalue(), tuple(files))
