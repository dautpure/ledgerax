"""Bank reconciliation: import statements, link bank lines to documents, match on request.

Linking a bank line posts the payment to the ledger and updates the
document:

* invoice: debit the bank, credit accounts receivable (a credit-note refund
  the other way round); the invoice is *paid* once fully linked;
* bill: debit accounts payable, credit the bank; *paid* once fully linked;
* expense paid from the bank: already booked against the bank when entered,
  so the link only records which bank line it was (no new posting);
* VAT quarter: debit (or credit for a refund) the VAT settlement account;
* ledger account: bank charges, interest, tax;
* transfer between the company's own bank accounts: each side books its bank
  account against *Money in transit*, so the transfer counts once, whichever
  statement is uploaded first, and the transit account returns to zero when
  both sides are in.

Removing a link reverses its posting and opens the document again.

Nothing is matched automatically. :func:`auto_match` runs only when the
user presses a Match button, and it never touches a bank line or document
that already has a link.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import Q

from ledgerax.attachments import services as attachments
from ledgerax.bank.csv_import import ParsedLine, fingerprints, normalise_iban
from ledgerax.bank.models import BankAccount, BankImport, BankMatch, BankRule, BankTransaction
from ledgerax.bank.statement_files import EXTENSIONS, Statement, read_statement
from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, LedgerAccount, VatPeriod
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.purchases.models import Bill, Expense
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User


#: Statement files the attachments store doesn't take from other screens.
STATEMENT_TYPES: attachments.FileTypes = {
    ".940": ("text/plain", ()),
    ".mt940": ("text/plain", ()),
    ".sta": ("text/plain", ()),
    ".swi": ("text/plain", ()),
    ".zip": ("application/zip", (b"PK\x03\x04",)),
}


class BankError(ValueError):
    """A bank action can't be done; the message is shown to the user."""


# --- Bank accounts and import -------------------------------------------------


def default_bank_account(company: Company) -> BankAccount:
    """The company's first bank account, creating one on the ``1100 Bank`` ledger account.

    Args:
        company: The company.

    Returns:
        The bank account.
    """
    found = BankAccount.objects.filter(company=company).order_by("id").first()
    if found:
        return found
    ensure_chart(company)
    with system_setup():  # standard set-up, allowed in a read-only session
        return BankAccount.objects.create(
            account_id=company.account_id,
            company=company,
            name="Business account",
            iban=normalise_iban(company.iban),
            ledger_account=system_account(company, "bank"),
        )


@dataclass(frozen=True)
class ImportResult:
    """Outcome of one upload.

    Attributes:
        bank_import: The stored upload.
        new: Lines added.
        duplicates: Lines skipped because they were already imported.
        gap: What the file's lines fall short of its own balances.
    """

    bank_import: BankImport
    new: int
    duplicates: int
    gap: Decimal = ZERO


def _from_other_format(
    bank_account: BankAccount,
    lines: list[ParsedLine],
    prints: list[str],
    existing: set[str],
    file_format: str,
) -> list[bool]:
    """Spot lines that were imported before from a file in another format.

    The same payment has different texts in a CSV and in a CAMT or MT940
    file, so its fingerprint differs. Per date and amount, as many lines are
    taken to be the same as the other formats already brought in.

    Args:
        bank_account: The account.
        lines: Parsed lines.
        prints: Fingerprint per line.
        existing: Those already imported.
        file_format: Format of this file.

    Returns:
        Per line, whether it was imported before, by fingerprint or as above.
    """
    known = [fp in existing for fp in prints]
    dates = [ln.date for ln in lines]
    if not dates:
        return known
    seen: Counter[tuple[dt.date, Decimal]] = Counter(
        BankTransaction.objects.filter(
            bank_account=bank_account,
            bank_import__isnull=False,
            date__range=(min(dates), max(dates)),
        )
        .exclude(bank_import__file_format=file_format)
        .exclude(fingerprint__in=existing)
        .values_list("date", "amount")
    )
    out = []
    for ln, is_known in zip(lines, known, strict=True):
        same = not is_known and seen[(ln.date, ln.amount)] > 0
        if same:
            seen[(ln.date, ln.amount)] -= 1
        out.append(is_known or same)
    return out


def import_lines(
    bank_account: BankAccount,
    lines: list[ParsedLine],
    file_name: str,
    user: User | None = None,
    *,
    statement: Statement | None = None,
    data: bytes | None = None,
) -> ImportResult:
    """Store parsed statement lines, skipping lines imported before.

    Args:
        bank_account: The account the statement belongs to.
        lines: Parsed lines.
        file_name: Name of the uploaded file.
        user: Who uploads.
        statement: Format and balances of the file the lines came from.
        data: The file itself, kept as proof for the legal retention period.

    Returns:
        What was added.

    Raises:
        BankError: If the file belongs to another IBAN.
    """
    own = {ln.own_iban for ln in lines if ln.own_iban}
    iban = normalise_iban(bank_account.iban)
    if iban and own and own != {iban}:
        raise BankError(
            f"This statement is for {', '.join(sorted(own))}, not for {bank_account} ({iban})."
        )
    if len(own) > 1:
        raise BankError("This file has lines of several bank accounts. Export one at a time.")
    company = bank_account.company
    file_format = statement.format if statement else BankImport.Format.CSV
    prints = fingerprints(lines)
    existing = set(
        BankTransaction.objects.filter(
            bank_account=bank_account, fingerprint__in=prints
        ).values_list("fingerprint", flat=True)
    )
    skip = _from_other_format(bank_account, lines, prints, existing, file_format)
    with transaction.atomic():
        upload = BankImport.objects.create(
            account_id=company.account_id,
            company=company,
            bank_account=bank_account,
            file_name=file_name[:200],
            rows_total=len(lines),
            file_format=file_format,
            closing_balance=statement.closing_balance if statement else None,
            closing_date=statement.closing_date if statement else None,
            created_by=user,
        )
        new = [
            BankTransaction(
                account_id=company.account_id,
                company=company,
                bank_account=bank_account,
                bank_import=upload,
                date=ln.date,
                amount=ln.amount,
                counterparty_name=ln.counterparty_name,
                counterparty_iban=ln.counterparty_iban,
                description=ln.description,
                reference=ln.reference,
                fingerprint=fp,
            )
            for ln, fp, seen in zip(lines, prints, skip, strict=True)
            if not seen
        ]
        BankTransaction.objects.bulk_create(new)
        upload.rows_new = len(new)
        upload.rows_duplicate = len(lines) - len(new)
        upload.save(update_fields=["rows_new", "rows_duplicate"])
        if not iban and len(own) == 1:
            bank_account.iban = own.pop()
            bank_account.save(update_fields=["iban"])
        if data is not None:
            _keep_file(upload, data, file_name, user)
        audit.record(
            "bank.import",
            obj=upload,
            summary=f"Imported {upload.rows_new} bank lines into {bank_account}",
            changes={"new": upload.rows_new, "duplicates": upload.rows_duplicate},
        )
    gap = statement.gap if statement else ZERO
    return ImportResult(upload, upload.rows_new, upload.rows_duplicate, gap)


def _keep_file(upload: BankImport, data: bytes, file_name: str, user: User | None) -> None:
    """Keep the statement file itself as an attachment of the upload.

    Args:
        upload: The upload.
        data: The file's bytes.
        file_name: Its name.
        user: Who uploaded it.
    """
    name = file_name or "statement"
    if not name.lower().endswith(EXTENSIONS):
        name += {"camt": ".xml", "mt940": ".940"}.get(upload.file_format, ".csv")
    attachments.add(
        upload,
        [SimpleUploadedFile(name[-200:], data)],
        user,
        f"Bank statement {upload.bank_account}"[:200],
        extra_types=STATEMENT_TYPES,
    )


def import_statement(
    bank_account: BankAccount, data: bytes, file_name: str, user: User | None = None
) -> ImportResult:
    """Read a statement (CSV, CAMT.053, MT940 or zip), store its new lines and keep the file.

    Args:
        bank_account: The account the statement belongs to.
        data: The file's bytes.
        file_name: Name of the uploaded file.
        user: Who uploads.

    Returns:
        What was added.

    Raises:
        StatementError: If the file can't be read.
        BankError: If the file belongs to another IBAN.
    """
    statement = read_statement(data)
    return import_lines(
        bank_account, statement.lines, file_name, user, statement=statement, data=data
    )


def delete_import(upload: BankImport, user: User | None = None) -> int:
    """Remove an upload and its lines, if none of them is linked yet.

    The file itself stays in storage for the retention period, like every
    removed attachment.

    Args:
        upload: The upload.
        user: Who deletes it.

    Returns:
        The number of lines removed.

    Raises:
        BankError: If a line of the upload is linked.
    """
    if BankMatch.objects.filter(transaction__bank_import=upload).exists():
        raise BankError("Some lines of this upload are linked. Remove those links first.")
    with transaction.atomic():
        count, _ = upload.transactions.all().delete()
        for att in attachments.for_record(upload):
            attachments.withdraw(att, "statement upload deleted")
        audit.record("bank.import_delete", obj=upload, summary=f"Deleted upload {upload}")
        upload.delete()
    return count


# --- Open amounts -------------------------------------------------------------


def _linked(qs: Iterable[BankMatch]) -> Decimal:
    """Sum of link amounts.

    Args:
        qs: Links.

    Returns:
        The total.
    """
    return sum((m.amount for m in qs), ZERO)


def invoice_open_amount(invoice: Invoice) -> Decimal:
    """What is still to be received (invoice) or refunded (credit note, negative).

    Args:
        invoice: A finalised invoice or credit note.

    Returns:
        The open amount in the direction of the bank flow: positive for an
        invoice, negative for a credit note; zero when settled.
    """
    if invoice.status != Invoice.Status.OPEN:
        return ZERO
    return invoice.signed_total - _linked(invoice.bank_matches.all())  # type: ignore[attr-defined]


def bill_open_amount(bill: Bill) -> Decimal:
    """What is still to be paid on a bill, as a negative bank amount.

    Args:
        bill: An approved bill.

    Returns:
        Negative open amount; zero when paid.
    """
    if bill.status != Bill.Status.OPEN:
        return ZERO
    return -bill.total - _linked(bill.bank_matches.all())  # type: ignore[attr-defined]


def vat_open_amount(period: VatPeriod) -> Decimal:
    """What is still to be paid to (negative) or received from (positive) the Belastingdienst.

    Args:
        period: A finalised VAT quarter.

    Returns:
        The open amount as a bank amount; zero when settled or not final.
    """
    if period.is_open or period.payable is None:
        return ZERO
    return -period.payable - _linked(period.bank_matches.all())  # type: ignore[attr-defined]


def _refresh_tx(tx: BankTransaction) -> None:
    """Recompute a bank line's status from its links.

    Args:
        tx: The bank line.
    """
    linked = _linked(BankMatch.objects.filter(transaction=tx))
    if not linked:
        status = BankTransaction.Status.UNMATCHED
    elif linked == tx.amount:
        status = BankTransaction.Status.MATCHED
    else:
        status = BankTransaction.Status.PARTIAL
    if tx.status != status:
        tx.status = status
        tx.save(update_fields=["status"])


def _refresh_invoice(invoice: Invoice) -> None:
    """Mark an invoice paid when fully linked, or open again when a link is removed.

    Args:
        invoice: The invoice or credit note.
    """
    invoice.refresh_from_db()
    if invoice.status not in {Invoice.Status.OPEN, Invoice.Status.PAID}:
        return
    links = list(invoice.bank_matches.select_related("transaction"))  # type: ignore[attr-defined]
    if invoice.payment_entry_id and not links:
        return  # paid by hand in phase 2
    paid = _linked(links)
    if links and paid == invoice.signed_total:
        invoice.status = Invoice.Status.PAID
        invoice.paid_on = max(m.transaction.date for m in links)
    elif invoice.status == Invoice.Status.PAID and not invoice.payment_entry_id:
        invoice.status = Invoice.Status.OPEN
        invoice.paid_on = None
    else:
        return
    invoice.save(update_fields=["status", "paid_on"])


def _refresh_bill(bill: Bill) -> None:
    """Mark a bill paid when fully linked, or open again when a link is removed.

    Args:
        bill: The bill.
    """
    bill.refresh_from_db()
    if bill.status not in {Bill.Status.OPEN, Bill.Status.PAID}:
        return
    links = list(bill.bank_matches.select_related("transaction"))  # type: ignore[attr-defined]
    if bill.payment_entry_id and not links:
        return
    paid = _linked(links)
    if links and paid == -bill.total:
        bill.status = Bill.Status.PAID
        bill.paid_on = max(m.transaction.date for m in links)
    elif bill.status == Bill.Status.PAID and not bill.payment_entry_id:
        bill.status = Bill.Status.OPEN
        bill.paid_on = None
    else:
        return
    bill.save(update_fields=["status", "paid_on"])


# --- Linking ------------------------------------------------------------------


def _amount_for(tx: BankTransaction, open_amount: Decimal, amount: Decimal | None) -> Decimal:
    """Decide how much of a bank line to link to a document.

    Args:
        tx: The bank line.
        open_amount: The document's open amount (signed like a bank amount).
        amount: Amount the user typed, if any.

    Returns:
        The amount to link.

    Raises:
        BankError: If there is nothing left to link or the amount doesn't fit.
    """
    remaining = tx.remaining
    if amount is None:
        if not open_amount:
            raise BankError("Nothing is open on this document.")
        if (open_amount > 0) == (remaining > 0) and abs(open_amount) > abs(remaining):
            amount = remaining  # partial payment
        else:
            amount = open_amount
    amount = money(amount)
    if not amount:
        raise BankError("Enter an amount other than zero.")
    if open_amount and (amount > 0) != (open_amount > 0):
        raise BankError("The amount runs the wrong way for this document.")
    if open_amount and abs(amount) > abs(open_amount):
        raise BankError(f"Only {abs(open_amount)} is open on this document.")
    after = remaining - amount
    if after and (after > 0) != (tx.amount > 0):
        raise BankError(f"Only {abs(remaining)} of this bank line is left to link.")
    return amount


def _post(
    tx: BankTransaction,
    other: LedgerAccount,
    amount: Decimal,
    text: str,
    ref: str,
    user: User | None,
    **kw: object,
) -> JournalEntry:
    """Post a bank movement against another account.

    Args:
        tx: The bank line.
        other: The account on the other side.
        amount: Signed bank amount (positive = money in).
        text: Entry description.
        ref: Reference shown in the journal.
        user: Who posts it.
        **kw: Extra fields for the other account's line (e.g. ``contact``).

    Returns:
        The entry.
    """
    bank = tx.bank_account.ledger_account
    return post_entry(
        tx.company,
        tx.date,
        text[:200],
        [
            Line(bank, debit=amount, description=tx.counterparty_name[:200]),
            Line(other, credit=amount, **kw),  # type: ignore[arg-type]
        ],
        source=JournalEntry.Source.BANK,
        reference=ref,
        user=user,
    )


def _create(
    tx: BankTransaction, kind: str, amount: Decimal, entry: JournalEntry | None, **kw: object
) -> BankMatch:
    """Store a link and refresh the bank line's status.

    Args:
        tx: The bank line.
        kind: :class:`BankMatch.Kind` value.
        amount: Linked amount.
        entry: Posting made for it, if any.
        **kw: Target and other fields.

    Returns:
        The link.
    """
    match = BankMatch.objects.create(
        account_id=tx.account_id,
        transaction=tx,
        kind=kind,
        amount=amount,
        journal_entry=entry,
        **kw,
    )
    _refresh_tx(tx)
    audit.record(
        "bank.link",
        obj=match,
        summary=f"Linked bank line {tx} to {match.target_label} ({amount})"[:300],
        changes={"auto": bool(kw.get("is_auto"))},
    )
    return match


def _lock(tx: BankTransaction) -> BankTransaction:
    """Re-read a bank line with a row lock so two links can't overspend it.

    Args:
        tx: The bank line.

    Returns:
        The locked, fresh row.
    """
    return (
        BankTransaction.objects.select_for_update()
        .select_related("bank_account__ledger_account", "company")
        .get(pk=tx.pk)
    )


def link_invoice(
    tx: BankTransaction,
    invoice: Invoice,
    amount: Decimal | None = None,
    user: User | None = None,
    *,
    auto: bool = False,
) -> BankMatch:
    """Link a bank line to an invoice (payment) or credit note (refund).

    Args:
        tx: The bank line.
        invoice: An open invoice or credit note of the same company.
        amount: Part to link; defaults to the open amount (or what is left
            of the bank line, for a partial payment).
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The link.

    Raises:
        BankError: If the invoice isn't open or the amount doesn't fit.
    """
    if invoice.company_id != tx.company_id:
        raise BankError("That invoice belongs to another company.")
    if invoice.status != Invoice.Status.OPEN:
        raise BankError(f"{invoice} is not open.")
    with transaction.atomic():
        tx = _lock(tx)
        value = _amount_for(tx, invoice_open_amount(invoice), amount)
        company = tx.company
        label = "Refund" if invoice.is_credit_note else "Payment"
        entry = _post(
            tx,
            system_account(company, "receivables"),
            value,
            f"{label} {invoice.number} {invoice.contact.name}",
            invoice.number,
            user,
            contact=invoice.contact,
        )
        match = _create(
            tx, BankMatch.Kind.INVOICE, value, entry, invoice=invoice, is_auto=auto, created_by=user
        )
        _refresh_invoice(invoice)
    return match


def link_bill(
    tx: BankTransaction,
    bill: Bill,
    amount: Decimal | None = None,
    user: User | None = None,
    *,
    auto: bool = False,
) -> BankMatch:
    """Link a bank line to a supplier bill it pays.

    Args:
        tx: The bank line (money out).
        bill: An open bill of the same company.
        amount: Part to link (negative); defaults to the open amount.
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The link.

    Raises:
        BankError: If the bill isn't open or the amount doesn't fit.
    """
    if bill.company_id != tx.company_id:
        raise BankError("That bill belongs to another company.")
    if bill.status != Bill.Status.OPEN:
        raise BankError(f"Bill {bill.supplier_reference} is not open.")
    with transaction.atomic():
        tx = _lock(tx)
        value = _amount_for(tx, bill_open_amount(bill), amount)
        entry = _post(
            tx,
            system_account(tx.company, "payables"),
            value,
            f"Payment bill {bill.supplier_reference} {bill.contact.name}",
            bill.supplier_reference[:40],
            user,
            contact=bill.contact,
        )
        match = _create(
            tx, BankMatch.Kind.BILL, value, entry, bill=bill, is_auto=auto, created_by=user
        )
        _refresh_bill(bill)
    return match


def link_expense(
    tx: BankTransaction, expense: Expense, user: User | None = None, *, auto: bool = False
) -> BankMatch:
    """Link a bank line to an expense that was paid from the bank.

    The expense already credited the company's main bank ledger account
    when it was entered, so nothing new is posted. If the bank line is on a
    different bank account, the amount is moved between the two.

    Args:
        tx: The bank line (money out).
        expense: A posted, not voided expense paid from the bank.
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The link.

    Raises:
        BankError: If the expense wasn't paid from the bank, is void, is
            already linked, or the amount doesn't fit.
    """
    if expense.company_id != tx.company_id:
        raise BankError("That expense belongs to another company.")
    if (
        expense.paid_from != Expense.PaidFrom.BANK
        or expense.is_void
        or not expense.journal_entry_id
    ):
        raise BankError("Only posted expenses paid from the company bank account can be linked.")
    if expense.bank_matches.exists():  # type: ignore[attr-defined]
        raise BankError("This expense is already linked to a bank line.")
    with transaction.atomic():
        tx = _lock(tx)
        value = _amount_for(tx, -expense.gross_amount, None)
        if value != -expense.gross_amount:
            raise BankError("The bank line must cover the whole expense.")
        entry = None
        main = system_account(tx.company, "bank")
        if tx.bank_account.ledger_account_id != main.pk:
            entry = _post(
                tx,
                main,
                value,
                f"Expense {expense.merchant} paid from {tx.bank_account}",
                f"EXP-{expense.pk}",
                user,
            )
        return _create(
            tx, BankMatch.Kind.EXPENSE, value, entry, expense=expense, is_auto=auto, created_by=user
        )


def link_vat(
    tx: BankTransaction,
    period: VatPeriod,
    amount: Decimal | None = None,
    user: User | None = None,
    *,
    auto: bool = False,
) -> BankMatch:
    """Link a bank line to a VAT return payment (or refund).

    Args:
        tx: The bank line.
        period: A finalised VAT quarter of the same company.
        amount: Part to link; defaults to the open amount.
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The link.

    Raises:
        BankError: If the quarter isn't finalised or the amount doesn't fit.
    """
    if period.company_id != tx.company_id:
        raise BankError("That VAT quarter belongs to another company.")
    if period.is_open:
        raise BankError(f"Finalise the VAT return {period} before linking its payment.")
    with transaction.atomic():
        tx = _lock(tx)
        value = _amount_for(tx, vat_open_amount(period), amount)
        entry = _post(
            tx,
            system_account(tx.company, "vat_settlement"),
            value,
            f"VAT return {period} {'refund' if value > 0 else 'payment'}",
            f"VAT {period}",
            user,
        )
        return _create(
            tx, BankMatch.Kind.VAT, value, entry, vat_period=period, is_auto=auto, created_by=user
        )


def link_ledger(
    tx: BankTransaction,
    account: LedgerAccount,
    amount: Decimal | None = None,
    description: str = "",
    user: User | None = None,
    *,
    auto: bool = False,
) -> BankMatch:
    """Book (part of) a bank line straight to a ledger account.

    For bank charges, interest, tax payments, salary and loans. The ledger
    account of another own bank account is booked as a transfer
    (:func:`link_transfer`). Costs with VAT are better entered as
    an expense or bill and linked from there, so the VAT is reclaimed.

    Args:
        tx: The bank line.
        account: Account for the other side.
        amount: Part to book; defaults to what is left of the line.
        description: Booking text; defaults to the bank description.
        user: Who books it.
        auto: True when booked by a bank rule.

    Returns:
        The link.

    Raises:
        BankError: If the account is wrong or the amount doesn't fit.
    """
    if account.company_id != tx.company_id or not account.is_active:
        raise BankError("Pick an active account of this company.")
    if account.pk == tx.bank_account.ledger_account_id:
        raise BankError("Pick an account other than this bank account itself.")
    own = BankAccount.objects.filter(company_id=tx.company_id, ledger_account=account).first()
    if own is not None:  # booking the bank account directly would count its own statement twice
        return link_transfer(tx, own, amount=amount, user=user, auto=auto)
    with transaction.atomic():
        tx = _lock(tx)
        remaining = tx.remaining
        value = _amount_for(tx, remaining, amount if amount is not None else remaining)
        text = (description or tx.description or tx.counterparty_name or "Bank")[:200]
        entry = _post(tx, account, value, text, tx.reference[:40], user, description=text)
        return _create(
            tx,
            BankMatch.Kind.LEDGER,
            value,
            entry,
            ledger_account=account,
            description=text,
            is_auto=auto,
            created_by=user,
        )


@dataclass(frozen=True)
class TransferSide:
    """A bank line that may be the other side of a transfer between own accounts.

    Attributes:
        tx: The line on the other account.
        match: Its link, if that side is booked already.
        direct: That link was booked straight to this account's ledger
            account (before Ledgerax used *Money in transit*), so this side
            is in the books as well.
    """

    tx: BankTransaction
    match: BankMatch | None = None

    @property
    def direct(self) -> bool:
        """True when the other side's posting already covers this side."""
        return self.match is not None and self.match.transfer_account_id is None


def transfer_sides(company: Company, tx: BankTransaction | None = None) -> list[TransferSide]:
    """Bank lines still waiting for the other side of a transfer.

    Args:
        company: The company.
        tx: Only look at this line, if given.

    Returns:
        Lines without any link, transfers of which only one side is known,
        and lines booked straight to another bank account.
    """
    accounts = dict(BankAccount.objects.filter(company=company).values_list("ledger_account", "id"))
    if len(accounts) < 2:
        return []
    free = BankTransaction.objects.filter(
        company=company, status=BankTransaction.Status.UNMATCHED
    ).select_related("bank_account")
    booked = BankMatch.objects.filter(
        Q(transfer_account__isnull=False)
        | Q(ledger_account__in=accounts, journal_entry__isnull=False),
        transaction__company=company,
        other_side__isnull=True,
    ).select_related("transaction__bank_account", "ledger_account")
    if tx is not None:
        free, booked = free.filter(pk=tx.pk), booked.filter(transaction=tx)
    return [TransferSide(line) for line in free] + [
        TransferSide(m.transaction, m) for m in booked if m.amount == m.transaction.amount
    ]


def _fits(tx: BankTransaction, side: TransferSide) -> bool:
    """Whether a line can be the other side of a transfer.

    Args:
        tx: The bank line, without links.
        side: The candidate.

    Returns:
        True for the opposite amount on another account, unless that side is
        already booked as a transfer with a third account.
    """
    if side.tx.bank_account_id == tx.bank_account_id or side.tx.amount != -tx.amount:
        return False
    if side.match is None:
        return True
    if side.direct:
        return side.match.ledger_account_id == tx.bank_account.ledger_account_id
    return side.match.transfer_account_id == tx.bank_account_id


def link_transfer(
    tx: BankTransaction,
    account: BankAccount,
    other: BankTransaction | None = None,
    amount: Decimal | None = None,
    user: User | None = None,
    *,
    auto: bool = False,
) -> BankMatch:
    """Book a bank line as a transfer to or from another own bank account.

    Both sides are booked against *Money in transit*. With ``other`` both
    lines are linked at once; without it the transfer waits until the other
    account's statement is uploaded and that line is linked too.

    Args:
        tx: The bank line.
        account: The company's other bank account.
        other: The matching line on that account, if it is there already.
        amount: Part of the line to book, when ``other`` isn't given.
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The link on ``tx``.

    Raises:
        BankError: If the accounts or amounts don't fit.
    """
    if account.company_id != tx.company_id or account.pk == tx.bank_account_id:
        raise BankError("Pick another bank account of this company.")
    if other is not None and other.bank_account_id != account.pk:
        raise BankError("That line isn't on the chosen bank account.")
    with transaction.atomic():
        # Lock in a fixed order, so two people linking both sides can't block each other.
        locked = {t.pk: _lock(t) for t in sorted((t for t in (tx, other) if t), key=lambda t: t.pk)}
        tx = locked[tx.pk]
        side = None
        if other is not None:
            side = next(iter(transfer_sides(tx.company, locked[other.pk])), None)
            if side is None or tx.remaining != tx.amount or not _fits(tx, side):
                raise BankError("These two lines don't form one transfer.")
        value = _amount_for(tx, tx.remaining, amount if amount is not None else tx.remaining)
        if side is not None and side.direct:  # booked in full on the other side
            mine = _create(
                tx,
                BankMatch.Kind.LEDGER,
                value,
                None,
                ledger_account=account.ledger_account,
                transfer_account=account,
                is_auto=auto,
                created_by=user,
            )
        else:
            mine = _transfer_side(tx, account, value, user, auto=auto)
        if side is not None:
            theirs = side.match or _transfer_side(
                locked[side.tx.pk], tx.bank_account, side.tx.amount, user, auto=auto
            )
            theirs.other_side, mine.other_side = mine, theirs
            theirs.save(update_fields=["other_side"])
            mine.save(update_fields=["other_side"])
    return mine


def _transfer_side(
    tx: BankTransaction, account: BankAccount, value: Decimal, user: User | None, *, auto: bool
) -> BankMatch:
    """Book one side of a transfer against *Money in transit*.

    Args:
        tx: The locked bank line.
        account: The other bank account.
        value: Signed amount.
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The link.
    """
    transit = system_account(tx.company, "transit")
    text = f"Transfer {'to' if value < 0 else 'from'} {account}"[:200]
    return _create(
        tx,
        BankMatch.Kind.LEDGER,
        value,
        _post(tx, transit, value, text, tx.reference[:40], user, description=text),
        ledger_account=transit,
        transfer_account=account,
        description=text,
        is_auto=auto,
        created_by=user,
    )


def unlink(match: BankMatch, user: User | None = None) -> None:
    """Remove a link: reverse its posting and reopen the document.

    When the other side of a transfer has no posting of its own (this link's
    posting covers it), that link is removed as well.

    Args:
        match: The link.
        user: Who removes it.
    """
    with transaction.atomic():
        tx = _lock(match.transaction)
        twin = match.other_side
        if twin is not None and twin.journal_entry_id is None:
            twin_tx = twin.transaction
            twin.delete()
            _refresh_tx(twin_tx)
        if match.journal_entry is not None:
            reverse_entry(
                match.journal_entry,
                description=f"Bank link removed: {match.journal_entry.description}"[:200],
                user=user,
            )
        invoice, bill = match.invoice, match.bill
        audit.record(
            "bank.unlink",
            obj=match,
            summary=f"Removed link of bank line {tx} to {match.target_label}"[:300],
        )
        match.delete()
        _refresh_tx(tx)
        if invoice is not None:
            _refresh_invoice(invoice)
        if bill is not None:
            _refresh_bill(bill)


# --- Suggestions and the Match buttons ----------------------------------------

_WORD = re.compile(r"[a-z0-9]{3,}")
_LEGAL = {"b.v.", "bv", "n.v.", "nv", "gmbh", "ltd", "bvba", "the", "and", "pty", "inc", "group"}


def _words(text: str) -> set[str]:
    """Significant lower-case words of a name, without legal forms.

    Args:
        text: A name.

    Returns:
        The words.
    """
    return {w for w in _WORD.findall(text.lower()) if w not in _LEGAL}


def _name_matches(tx: BankTransaction, name: str) -> bool:
    """Whether the bank line's counterparty looks like a contact name.

    Args:
        tx: The bank line.
        name: Contact name.

    Returns:
        True if they share a significant word.
    """
    return bool(_words(name) & _words(tx.counterparty_name or tx.description))


def _contains(text: str, needle: str) -> bool:
    """Whether a document number appears in a text, ignoring spaces and case.

    Args:
        text: Bank line text.
        needle: Invoice number or supplier reference.

    Returns:
        True if found.
    """
    if not needle or len(needle) < 4:
        return False
    squash = re.sub(r"\s+", "", text).lower()
    return re.sub(r"\s+", "", needle).lower() in squash


@dataclass(frozen=True)
class Suggestion:
    """A document a bank line might pay.

    Attributes:
        kind: :class:`BankMatch.Kind` value.
        obj: The invoice, bill, expense or VAT quarter.
        label: What to show.
        open_amount: Its open amount, signed like a bank amount.
        score: Higher is more likely; 100 means certain enough for auto-match.
        reason: Why it was suggested.
    """

    kind: str
    obj: object
    label: str
    open_amount: Decimal
    score: int
    reason: str


def _score(tx: BankTransaction, open_amount: Decimal, number: str, name: str) -> tuple[int, str]:
    """Score how well a document fits a bank line.

    Args:
        tx: The bank line.
        open_amount: The document's open amount.
        number: Document number to look for in the bank text.
        name: Contact name.

    Returns:
        ``(score, reason)``; 0 if it doesn't fit at all.
    """
    if not open_amount or (open_amount > 0) != (tx.amount > 0):
        return 0, ""
    same = open_amount == tx.remaining
    has_number = _contains(tx.text, number)
    has_name = _name_matches(tx, name)
    if same and has_number:
        return 100, "amount and number match"
    if same and has_name:
        return 90, "amount and name match"
    if has_number:
        return 70, "number matches"
    if same:
        return 50, "amount matches"
    if has_name:
        return 30, "name matches"
    return 0, ""


@dataclass(frozen=True)
class OpenDocuments:
    """Everything a company has open, loaded once to score many bank lines.

    Attributes:
        invoices: Open invoices and credit notes with their open amounts.
        bills: Open bills with their open amounts.
        expenses: Unlinked expenses paid from the bank, by gross amount.
        receipts: Receipts booked as two or more unlinked bank-paid expenses,
            with their total.
        periods: Finalised VAT quarters with an open amount.
        sides: Lines that may be the other side of a transfer, by amount.
        own_accounts: The company's bank accounts with an IBAN.
    """

    invoices: list[tuple[Invoice, Decimal]]
    bills: list[tuple[Bill, Decimal]]
    expenses: dict[Decimal, list[Expense]]
    receipts: list[tuple[Any, int, Decimal]]
    periods: list[tuple[VatPeriod, Decimal]]
    sides: dict[Decimal, list[TransferSide]]
    own_accounts: list[BankAccount]


def open_documents(company: Company) -> OpenDocuments:
    """Load the documents bank lines of a company can be linked to.

    Args:
        company: The company.

    Returns:
        The open documents.
    """
    expenses: dict[Decimal, list[Expense]] = {}
    for exp in Expense.objects.filter(
        company=company,
        paid_from=Expense.PaidFrom.BANK,
        reversal_entry__isnull=True,
        journal_entry__isnull=False,
        bank_matches__isnull=True,
    ):
        expenses.setdefault(exp.gross_amount, []).append(exp)
    sides: dict[Decimal, list[TransferSide]] = {}
    for side in transfer_sides(company):
        sides.setdefault(side.tx.amount, []).append(side)
    return OpenDocuments(
        sides=sides,
        own_accounts=list(BankAccount.objects.filter(company=company).exclude(iban="")),
        invoices=[
            (inv, invoice_open_amount(inv))
            for inv in Invoice.objects.filter(company=company, status=Invoice.Status.OPEN)
            .select_related("contact")
            .prefetch_related("bank_matches")
        ],
        bills=[
            (bill, bill_open_amount(bill))
            for bill in Bill.objects.filter(company=company, status=Bill.Status.OPEN)
            .select_related("contact")
            .prefetch_related("bank_matches")
        ],
        expenses=expenses,
        receipts=_open_receipts(company),
        periods=[
            (period, amount)
            for period in VatPeriod.objects.filter(company=company)
            .exclude(status=VatPeriod.Status.OPEN)
            .prefetch_related("bank_matches")
            if (amount := vat_open_amount(period))
        ],
    )


def suggestions(
    tx: BankTransaction, limit: int = 8, docs: OpenDocuments | None = None
) -> list[Suggestion]:
    """Documents a bank line probably pays, best first.

    Args:
        tx: The bank line.
        limit: Maximum number of suggestions.
        docs: The company's open documents, when scoring many lines at once;
            loaded here if omitted.

    Returns:
        Suggestions with a score above zero.
    """
    docs = docs or open_documents(tx.company)
    out = _transfer_suggestions(tx, docs)
    kind = Invoice.Kind.INVOICE if tx.amount > 0 else Invoice.Kind.CREDIT_NOTE
    for inv, open_amount in docs.invoices:
        if inv.kind != kind:
            continue
        score, why = _score(tx, open_amount, inv.number, inv.contact.name)
        if score:
            out.append(
                Suggestion("invoice", inv, f"{inv} · {inv.contact.name}", open_amount, score, why)
            )
    if tx.amount < 0:
        for bill, open_amount in docs.bills:
            score, why = _score(tx, open_amount, bill.supplier_reference, bill.contact.name)
            if score:
                label = f"Bill {bill.supplier_reference} · {bill.contact.name}"
                out.append(Suggestion("bill", bill, label, open_amount, score, why))
        window = (tx.date - dt.timedelta(days=10), tx.date + dt.timedelta(days=10))
        for exp in docs.expenses.get(-tx.remaining, []):
            near = window[0] <= exp.date <= window[1]
            named = _name_matches(tx, exp.merchant)
            score = 95 if near and named else 60 if near or named else 40
            reason = "amount, date and shop match" if score == 95 else "amount matches"
            label = f"Expense {exp.merchant} · {exp.date:%d-%m-%Y}"
            out.append(Suggestion("expense", exp, label, -exp.gross_amount, score, reason))
        out.extend(_receipt_suggestions(tx, window, docs))
    tax_office = "belastingdienst" in tx.text.lower()
    for period, open_amount in docs.periods:
        if (open_amount > 0) != (tx.amount > 0):
            continue
        same = open_amount == tx.remaining
        score = 100 if same and tax_office else 60 if same else 40 if tax_office else 0
        if score:
            reason = (
                "amount and Belastingdienst match"
                if score == 100
                else "amount matches"
                if same
                else "paid to the Belastingdienst"
            )
            out.append(
                Suggestion("vat", period, f"VAT return {period}", open_amount, score, reason)
            )
    out.sort(key=lambda s: -s.score)
    return out[:limit]


def _transfer_suggestions(tx: BankTransaction, docs: OpenDocuments) -> list[Suggestion]:
    """Transfers between own accounts a bank line may be part of.

    Args:
        tx: The bank line.
        docs: The company's open documents.

    Returns:
        Suggestions of kind ``transfer`` (the line on the other account is
        there) or ``own_account`` (only the account number is recognised).
    """
    if tx.status != BankTransaction.Status.UNMATCHED:
        return []
    out = []
    mine = normalise_iban(tx.bank_account.iban)
    names = _words(tx.company.name)
    for side in docs.sides.get(-tx.amount, []):
        if not _fits(tx, side) or abs((side.tx.date - tx.date).days) > 5:
            continue
        theirs = normalise_iban(side.tx.bank_account.iban)
        numbers = {tx.counterparty_iban, side.tx.counterparty_iban} - {""}
        if numbers - {mine, theirs}:
            continue  # one of the two names another account
        if numbers or side.match is not None:
            score, reason = 100, "amount and own account number match"
        elif names and names <= _words(tx.counterparty_name):
            score, reason = 90, "amount and your own name match"
        else:
            score, reason = 60, "opposite amount on your other account"
        if side.match is not None and not numbers:
            reason = "the other side of a booked transfer"
        label = f"Transfer {'to' if tx.amount < 0 else 'from'} {side.tx.bank_account}"
        out.append(Suggestion("transfer", side.tx, label, tx.amount, score, reason))
    if not out and tx.counterparty_iban:
        for account in docs.own_accounts:
            if (
                account.pk != tx.bank_account_id
                and normalise_iban(account.iban) == tx.counterparty_iban
            ):
                label = f"Transfer {'to' if tx.amount < 0 else 'from'} {account}"
                reason = "own account number"
                out.append(Suggestion("own_account", account, label, tx.amount, 95, reason))
    return out


def _open_receipts(company: Company) -> list[tuple[Any, int, Decimal]]:
    """Receipts booked as several bank-paid expenses, none of them linked yet.

    Args:
        company: The company.

    Returns:
        ``(receipt, number of expenses, total)`` per receipt.
    """
    from ledgerax.receipts.models import Receipt

    out = []
    for receipt in Receipt.objects.filter(
        company=company,
        status=Receipt.Status.BOOKED,
        booked_as=Receipt.BookedAs.EXPENSE,
    ).prefetch_related("expenses__bank_matches"):
        exps = [
            e
            for e in receipt.expenses.all()  # type: ignore[attr-defined]
            if e.paid_from == Expense.PaidFrom.BANK and not e.is_void
        ]
        if len(exps) < 2 or any(e.bank_matches.all() for e in exps):
            continue
        out.append((receipt, len(exps), sum((e.gross_amount for e in exps), ZERO)))
    return out


def _receipt_suggestions(
    tx: BankTransaction, window: tuple[dt.date, dt.date], docs: OpenDocuments
) -> list[Suggestion]:
    """Receipts booked as several expenses (one per VAT rate) that one bank line paid.

    A till receipt with 21% and 9% items becomes two expenses, but the card
    payment is one bank line for the total; this suggests linking both.

    Args:
        tx: The bank line (money out).
        window: Dates around the bank line to look in.
        docs: The company's open documents.

    Returns:
        Suggestions of kind ``receipt``.
    """
    out = []
    for receipt, count, total in docs.receipts:
        if total != -tx.remaining or not (
            receipt.receipt_date and window[0] <= receipt.receipt_date <= window[1]
        ):
            continue
        named = _name_matches(tx, receipt.supplier_name)
        card = bool(receipt.card_last4) and receipt.card_last4 in tx.text
        score = 95 if named or card else 60
        reason = "amount, date and shop match" if score == 95 else "amount and date match"
        label = f"Receipt {receipt.supplier_name} · {count} expenses"
        out.append(Suggestion("receipt", receipt, label, -total, score, reason))
    return out


@dataclass(frozen=True)
class Proposal:
    """What Ledgerax would suggest for an open bank line. Nothing is linked yet.

    Attributes:
        suggestions: Documents scoring at least :data:`LIKELY`, best first.
        rule: The bank rule that applies, if any.
        remaining: What is still to link on the line.
    """

    suggestions: list[Suggestion]
    rule: BankRule | None = None
    remaining: Decimal = ZERO

    @property
    def found(self) -> bool:
        """True when there is a document or a rule to suggest."""
        return bool(self.suggestions or self.rule)

    @property
    def pick(self) -> tuple[str, int] | None:
        """What ticking the line confirms: ``(kind, id)``.

        None when the user has to look first, because two documents fit
        equally well or the amount differs.
        """
        if self.suggestions:
            best = self.suggestions[0]
            tied = len(self.suggestions) > 1 and self.suggestions[1].score == best.score
            if tied or best.open_amount != self.remaining:
                return None
            return best.kind, best.obj.pk  # type: ignore[attr-defined]
        return ("rule", self.rule.pk) if self.rule else None

    @property
    def pick_label(self) -> str:
        """What ticking the line links it to, in words."""
        if self.pick is None:
            return ""
        if self.suggestions:
            return self.suggestions[0].label
        return str(self.rule.ledger_account) if self.rule else ""


#: Lowest score shown as a suggestion in the list (the amount or number fits).
LIKELY = 50


def active_rules(company: Company) -> list[BankRule]:
    """Active bank rules of a company, in the order auto-match tries them.

    Args:
        company: The company.

    Returns:
        The rules.
    """
    return list(
        BankRule.objects.filter(company=company, is_active=True).select_related("ledger_account")
    )


def proposals(company: Company, lines: Iterable[BankTransaction]) -> dict[int, Proposal]:
    """Suggest a document or a rule for many bank lines at once.

    Args:
        company: The company the lines belong to.
        lines: Bank lines that are not fully linked, with ``matches`` prefetched.

    Returns:
        ``{bank line id: proposal}`` for every line.
    """
    docs, rules = open_documents(company), active_rules(company)
    out = {}
    for tx in lines:
        likely = [s for s in suggestions(tx, docs=docs) if s.score >= LIKELY]
        rule = None
        if tx.status == BankTransaction.Status.UNMATCHED:
            rule = next((r for r in rules if r.applies_to(tx)), None)
        out[tx.pk] = Proposal(likely, rule, tx.remaining)
    return out


def link_receipt(
    tx: BankTransaction, receipt: object, user: User | None = None, *, auto: bool = False
) -> list[BankMatch]:
    """Link a bank line to every bank-paid expense booked from one receipt.

    Args:
        tx: The bank line (money out).
        receipt: A :class:`~ledgerax.receipts.models.Receipt` booked as expenses.
        user: Who links.
        auto: True when found by a Match button.

    Returns:
        The links, one per expense.

    Raises:
        BankError: If the receipt has no unlinked bank-paid expenses, or they
            don't fit the bank line.
    """
    exps = [
        e
        for e in receipt.expenses.all()  # type: ignore[attr-defined]
        if e.paid_from == Expense.PaidFrom.BANK and not e.is_void
    ]
    if not exps:
        raise BankError("This receipt has no expenses paid from the bank.")
    with transaction.atomic():
        return [link_expense(tx, e, user, auto=auto) for e in exps]


def link_suggestion(
    tx: BankTransaction, s: Suggestion, user: User | None = None, *, auto: bool = False
) -> BankMatch:
    """Link a bank line to a suggested document.

    Args:
        tx: The bank line.
        s: The suggestion.
        user: Who links.
        auto: True when done by a Match button.

    Returns:
        The link.
    """
    if s.kind == "invoice":
        return link_invoice(tx, s.obj, user=user, auto=auto)  # type: ignore[arg-type]
    if s.kind == "bill":
        return link_bill(tx, s.obj, user=user, auto=auto)  # type: ignore[arg-type]
    if s.kind == "expense":
        return link_expense(tx, s.obj, user=user, auto=auto)  # type: ignore[arg-type]
    if s.kind == "receipt":
        return link_receipt(tx, s.obj, user=user, auto=auto)[-1]
    if s.kind == "transfer":
        other: BankTransaction = s.obj  # type: ignore[assignment]
        return link_transfer(tx, other.bank_account, other, user=user, auto=auto)
    if s.kind == "own_account":
        return link_transfer(tx, s.obj, user=user, auto=auto)  # type: ignore[arg-type]
    return link_vat(tx, s.obj, user=user, auto=auto)  # type: ignore[arg-type]


@dataclass
class MatchResult:
    """What a Match button did.

    Attributes:
        linked: Links made.
        skipped: Bank lines looked at that got no link (no certain match).
    """

    linked: list[BankMatch]
    skipped: int = 0


def pending_count(company: Company) -> int:
    """Number of bank lines auto-match would look at: those without any link.

    Args:
        company: The company.

    Returns:
        The count.
    """
    return BankTransaction.objects.filter(
        company=company, status=BankTransaction.Status.UNMATCHED
    ).count()


def _unlinked_lines(company: Company, upload: BankImport | None = None) -> list[BankTransaction]:
    """Bank lines without any link yet (only these are auto-matched).

    Args:
        company: The company.
        upload: Only lines of this upload, if given.

    Returns:
        The lines, oldest first.
    """
    lines = BankTransaction.objects.filter(company=company, status=BankTransaction.Status.UNMATCHED)
    if upload is not None:
        lines = lines.filter(bank_import=upload)
    return list(
        lines.select_related("bank_account__ledger_account", "company").order_by("date", "id")
    )


def auto_match(
    company: Company, user: User | None = None, *, upload: BankImport | None = None
) -> MatchResult:
    """The auto-match buttons: link every unlinked bank line that has one certain match.

    A line is linked only when exactly one document scores 90 or more
    (amount plus number or name), or else when an active bank rule applies.
    Lines and documents that already have a link are never touched.

    Args:
        company: The company.
        user: Who pressed the button.
        upload: Only match the lines of this upload ("Upload and auto-match").

    Returns:
        The links made.
    """
    result = MatchResult([])
    rules = active_rules(company)
    used: set[tuple[str, int]] = set()
    for tx in _unlinked_lines(company, upload):
        if ("transfer", tx.pk) in used:
            continue  # linked a moment ago as the other side of a transfer
        best = [s for s in suggestions(tx) if s.score >= 90 and (s.kind, s.obj.pk) not in used]  # type: ignore[attr-defined]
        try:
            certain = best and (len(best) == 1 or best[0].score > best[1].score)
            if certain and _untouched(best[0]):
                result.linked.append(link_suggestion(tx, best[0], user, auto=True))
                if best[0].kind != "own_account":  # an account takes any number of transfers
                    used.add((best[0].kind, best[0].obj.pk))  # type: ignore[attr-defined]
                continue
            rule = next((r for r in rules if r.applies_to(tx)), None)
            if rule is not None:
                result.linked.append(apply_rule(tx, rule, user, auto=True))
                continue
        except (BankError, PostingError, IntegrityError):
            pass
        result.skipped += 1
    if result.linked:
        audit.record("bank.match_all", summary=f"Auto-match linked {len(result.linked)} bank lines")
    return result


def confirm_many(
    company: Company, picks: Iterable[tuple[int, str, int]], user: User | None = None
) -> MatchResult:
    """Confirm the suggestions a user ticked in the list.

    Each line is looked at again just before linking. It is skipped when its
    suggestion is no longer the one the user saw.

    Args:
        company: The company.
        picks: ``(bank line id, kind, id)`` of the suggestion shown; kind
            ``rule`` for a bank rule.
        user: Who confirms.

    Returns:
        The links made, and how many lines were skipped.
    """
    result = MatchResult([])
    for tx_id, kind, obj_id in picks:
        tx = (
            BankTransaction.objects.filter(company=company, pk=tx_id)
            .exclude(status=BankTransaction.Status.MATCHED)
            .select_related("bank_account__ledger_account", "company")
            .first()
        )
        if tx is None:
            # The other side of a transfer ticked in the same go is done already.
            if kind != "transfer" or not any(
                m.other_side is not None and m.other_side.transaction_id == tx_id
                for m in result.linked
            ):
                result.skipped += 1
            continue
        proposal = proposals(company, [tx])[tx.pk]
        if proposal.pick != (kind, obj_id):
            result.skipped += 1
            continue
        try:
            if kind == "rule":
                result.linked.append(apply_rule(tx, proposal.rule, user))  # type: ignore[arg-type]
            else:
                result.linked.append(link_suggestion(tx, proposal.suggestions[0], user))
        except (BankError, PostingError, IntegrityError):
            result.skipped += 1
    return result


def apply_rule(
    tx: BankTransaction, rule: BankRule, user: User | None = None, *, auto: bool = False
) -> BankMatch:
    """Book a bank line to the account of a bank rule.

    Args:
        tx: The bank line.
        rule: The rule.
        user: Who applies it.
        auto: True when done by a Match button.

    Returns:
        The link.
    """
    text = f"{rule.name}: {tx.description}"[:200]
    return link_ledger(tx, rule.ledger_account, description=text, user=user, auto=auto)


def _untouched(s: Suggestion) -> bool:
    """Whether a document has no bank link yet (auto-match never adds to one).

    Args:
        s: A suggestion.

    Returns:
        True if the document is free.
    """
    if s.kind in {"transfer", "own_account"}:
        return True  # only lines still waiting for their other side are suggested
    return not s.obj.bank_matches.exists()  # type: ignore[attr-defined]


def match_document(
    doc: Invoice | Bill | Expense | VatPeriod, user: User | None = None
) -> BankMatch | None:
    """The "Find bank payment" button on a document: link the one bank line that fits.

    Only unlinked bank lines and documents without a link are considered,
    and only a certain match (score 90 or more, unique) is linked.

    Args:
        doc: An open invoice or bill, an expense paid from the bank, or a
            finalised VAT quarter.
        user: Who pressed the button.

    Returns:
        The link, or None if no single certain match was found.

    Raises:
        BankError: If the document already has a bank link.
    """
    if doc.bank_matches.exists():  # type: ignore[union-attr]
        raise BankError("This already has a bank link. Remove it first to match again.")
    kind = {Invoice: "invoice", Bill: "bill", Expense: "expense", VatPeriod: "vat"}[type(doc)]
    hits: list[tuple[BankTransaction, Suggestion]] = []
    for tx in _unlinked_lines(doc.company):
        for s in suggestions(tx, limit=50):
            if s.kind == kind and s.obj.pk == doc.pk and s.score >= 90:  # type: ignore[attr-defined]
                hits.append((tx, s))
    if len(hits) != 1:
        return None
    tx, s = hits[0]
    return link_suggestion(tx, s, user, auto=True)


def candidate_lines(
    doc: Invoice | Bill | Expense | VatPeriod, limit: int = 10
) -> list[tuple[BankTransaction, int, str]]:
    """Unlinked bank lines that might pay a document, for the document's own page.

    Args:
        doc: The document.
        limit: Maximum number of lines.

    Returns:
        ``(bank line, score, reason)`` best first.
    """
    kind = {Invoice: "invoice", Bill: "bill", Expense: "expense", VatPeriod: "vat"}[type(doc)]
    out = []
    lines = BankTransaction.objects.filter(company=doc.company).exclude(
        status=BankTransaction.Status.MATCHED
    )
    for tx in lines.select_related("bank_account__ledger_account", "company").prefetch_related(
        "matches"
    ):
        for s in suggestions(tx, limit=50):
            if s.kind == kind and s.obj.pk == doc.pk:  # type: ignore[attr-defined]
                out.append((tx, s.score, s.reason))
    out.sort(key=lambda t: -t[1])
    return out[:limit]


def unmatched_count(company: Company) -> int:
    """Number of bank lines not fully linked, for the sidebar and dashboard.

    Args:
        company: The company.

    Returns:
        The count.
    """
    return (
        BankTransaction.objects.filter(company=company)
        .exclude(status=BankTransaction.Status.MATCHED)
        .count()
    )


def search_documents(company: Company, kind: str, q: str = "") -> list[object]:
    """Open documents of one kind for the manual "Link to" picker.

    Args:
        company: The company.
        kind: ``invoice``, ``bill``, ``expense`` or ``vat``.
        q: Optional search text (number, reference or name).

    Returns:
        Up to 50 documents.
    """
    q = q.strip()
    if kind == "invoice":
        qs = Invoice.objects.filter(company=company, status=Invoice.Status.OPEN).select_related(
            "contact"
        )
        if q:
            qs = qs.filter(Q(number__icontains=q) | Q(contact__name__icontains=q))
        return list(qs.order_by("issue_date")[:50])
    if kind == "bill":
        qs2 = Bill.objects.filter(company=company, status=Bill.Status.OPEN).select_related(
            "contact"
        )
        if q:
            qs2 = qs2.filter(Q(supplier_reference__icontains=q) | Q(contact__name__icontains=q))
        return list(qs2.order_by("bill_date")[:50])
    if kind == "expense":
        qs3 = Expense.objects.filter(
            company=company,
            paid_from=Expense.PaidFrom.BANK,
            reversal_entry__isnull=True,
            journal_entry__isnull=False,
            bank_matches__isnull=True,
        )
        if q:
            qs3 = qs3.filter(Q(merchant__icontains=q) | Q(description__icontains=q))
        return list(qs3.order_by("-date")[:50])
    return [
        p
        for p in VatPeriod.objects.filter(company=company).exclude(status=VatPeriod.Status.OPEN)
        if vat_open_amount(p)
    ]


def document_box(doc: Invoice | Bill | Expense | VatPeriod) -> dict[str, object]:
    """Context for the "Bank" card on an invoice, bill, expense or VAT return page.

    Args:
        doc: The document.

    Returns:
        ``links`` (existing links), ``candidates`` (bank lines that may pay
        what is still open), ``open_amount``, ``kind`` and ``can_match``
        (the Match button shows only while nothing is linked).
    """
    kind = {Invoice: "invoice", Bill: "bill", Expense: "expense", VatPeriod: "vat"}[type(doc)]
    links = list(doc.bank_matches.select_related("transaction__bank_account"))  # type: ignore[union-attr]
    if isinstance(doc, Invoice):
        open_amount = invoice_open_amount(doc)
    elif isinstance(doc, Bill):
        open_amount = bill_open_amount(doc)
    elif isinstance(doc, VatPeriod):
        open_amount = vat_open_amount(doc)
    else:
        payable = doc.paid_from == Expense.PaidFrom.BANK and not doc.is_void
        open_amount = -doc.gross_amount if payable and not links else ZERO
    return {
        "kind": kind,
        "doc": doc,
        "links": links,
        "open_amount": open_amount,
        "candidates": candidate_lines(doc) if open_amount else [],
        "can_match": bool(open_amount) and not links,
    }
