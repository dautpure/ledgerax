"""Receipt inbox: add files, read them, check, book, reject.

Flow: a file arrives (camera, upload, e-mail) and becomes a
:class:`~ledgerax.receipts.models.Receipt` in status *Reading*, with the file
attached. It is read in the background: as an e-invoice if it is one (exact,
free), else by AI when that is on and the plan has scans left. Then it waits
in *To review* until someone checks it and presses *Book*, which posts one
expense per VAT rate (paid at once) or a bill (paid later). Nothing is ever
booked without a person pressing *Book*.
"""

from __future__ import annotations

import contextvars
import datetime as dt
import hashlib
import logging
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import connection, transaction
from django.db.models import Model
from django.utils import timezone

from ledgerax.attachments import services as attachments
from ledgerax.attachments.models import Attachment
from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.posting import PostingError
from ledgerax.core import audit
from ledgerax.core.rls import tenant_context
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.purchases.services import approve_bill, post_expense
from ledgerax.receipts import checks, reader, suggest
from ledgerax.receipts.extraction import Extraction
from ledgerax.receipts.models import InboundEmail, Receipt
from ledgerax.tenancy.models import Account, Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

logger = logging.getLogger(__name__)

#: A receipt still "Reading" after this long was cut off (deploy, crash);
#: ``manage.py read_receipts`` picks it up again.
STUCK_AFTER = dt.timedelta(minutes=10)


class ReceiptError(ValueError):
    """A receipt can't be booked, rejected or read in its current state."""


# --- Plan scan limit ---------------------------------------------------------


@dataclass(frozen=True)
class ScanUsage:
    """AI scans an account used this calendar month.

    Attributes:
        used: Receipts read by AI this month.
        limit: Scans included in the plan, or None for no limit.
        enforced: True when the limit stops AI reading (setting), False
            when going over only warns.
    """

    used: int
    limit: int | None

    enforced: bool = False

    @property
    def left(self) -> int | None:
        """Scans left this month, or None for no limit."""
        return None if self.limit is None else max(0, self.limit - self.used)

    @property
    def share(self) -> int:
        """Percentage of the limit used (0 when there is no limit)."""
        if not self.limit:
            return 0
        return min(100, round(100 * self.used / self.limit))

    @property
    def reached(self) -> bool:
        """True once every included scan was used."""
        return self.limit is not None and self.used >= self.limit

    @property
    def near(self) -> bool:
        """True from 80% of the limit."""
        return self.limit is not None and self.share >= 80


def month_start(today: dt.date | None = None) -> dt.datetime:
    """Start of the current calendar month, in the site's time zone.

    Args:
        today: Date to use instead of today.

    Returns:
        An aware datetime.
    """
    today = today or timezone.localdate()
    return timezone.make_aware(dt.datetime(today.year, today.month, 1))


def scan_usage(account: Account) -> ScanUsage:
    """Count this month's AI scans against the account's plan.

    Args:
        account: The customer account.

    Returns:
        The usage.
    """
    used = Receipt.objects.filter(
        account=account, counts_as_scan=True, read_at__gte=month_start()
    ).count()
    limit = account.plan.max_receipt_scans if account.plan_id else None  # type: ignore[union-attr]
    return ScanUsage(used, limit, settings.LEDGERAX_RECEIPT_SCAN_LIMIT_MODE == "enforce")


def ai_enabled() -> bool:
    """Whether AI reading is switched on for this installation.

    Returns:
        True when ``LEDGERAX_RECEIPT_AI`` is ``bedrock``.
    """
    return settings.LEDGERAX_RECEIPT_AI == "bedrock"


# --- Adding and reading ------------------------------------------------------


def _sha256(upload: UploadedFile) -> str:
    """Hash an uploaded file without losing its position.

    Args:
        upload: The file.

    Returns:
        Hex SHA-256.
    """
    h = hashlib.sha256()
    for chunk in upload.chunks():
        h.update(chunk)
    upload.seek(0)
    return h.hexdigest()


def add_files(
    company: Company,
    uploads: Iterable[UploadedFile],
    user: User | None,
    source: str = Receipt.Source.UPLOAD,
    *,
    inbound_email: InboundEmail | None = None,
) -> list[Receipt]:
    """Put files in the inbox, one receipt per file, and start reading them.

    Args:
        company: The company.
        uploads: The files (checked like every attachment: type and size).
        user: Who added them.
        source: Camera, upload or e-mail.
        inbound_email: The e-mail the files came with.

    Returns:
        The new receipts (status *Reading*, or *To review* when read inline).

    Raises:
        ValidationError: If a file is refused; nothing is saved then.
    """
    files = attachments.check_files(uploads)
    created: list[Receipt] = []
    with transaction.atomic():
        for f in files:
            receipt = Receipt.objects.create(
                company=company,
                account_id=company.account_id,
                source=source,
                inbound_email=inbound_email,
                file_name=(f.name or "receipt")[:255],
                sha256=_sha256(f),
                uploaded_by=user,
            )
            attachments.add(receipt, [f], user)
            created.append(receipt)
        audit.record(
            "receipt.add",
            account_id=company.account_id,
            summary=f"{len(created)} receipt(s) added to the inbox of {company} "
            f"({Receipt.Source(source).label})",
        )
    ids = [r.pk for r in created]
    user_id = getattr(user, "pk", None)
    transaction.on_commit(lambda: start_reading(ids, company.account_id, user_id))
    return created


def start_reading(ids: list[int], account_id: int, user_id: int | None) -> None:
    """Read receipts, in a background thread unless configured inline.

    Args:
        ids: Receipt ids.
        account_id: Their account (the thread opens its own tenant context).
        user_id: Who added them.
    """
    if not settings.LEDGERAX_RECEIPTS_IN_BACKGROUND:
        _read_all(ids, account_id, user_id)
        return
    ctx = contextvars.copy_context()
    thread = threading.Thread(
        target=ctx.run,
        args=(_read_all, ids, account_id, user_id),
        name="ledgerax-receipts",
        daemon=True,
    )
    thread.start()


def _read_all(ids: list[int], account_id: int, user_id: int | None) -> None:
    """Read receipts one by one; one failure doesn't stop the rest.

    Args:
        ids: Receipt ids.
        account_id: Their account.
        user_id: Who added them.
    """
    try:
        with tenant_context(account_id, user_id):
            for receipt in Receipt.objects.filter(pk__in=ids, status=Receipt.Status.READING):
                try:
                    read_receipt(receipt)
                except Exception:
                    logger.exception("Reading receipt %s failed", receipt.pk)
                    receipt.status = Receipt.Status.TO_REVIEW
                    receipt.read_note = "Not read automatically; type the details in."
                    receipt.read_at = timezone.now()
                    receipt.save(update_fields=["status", "read_note", "read_at"])
    finally:
        if settings.LEDGERAX_RECEIPTS_IN_BACKGROUND:
            connection.close()


def receipt_file(receipt: Receipt) -> Attachment | None:
    """The file of a receipt.

    Args:
        receipt: The receipt.

    Returns:
        Its (first, not removed) attachment, or None.
    """
    return attachments.for_record(receipt).order_by("uploaded_at", "pk").first()


def read_receipt(receipt: Receipt, client: reader.AiClient | None = None) -> Receipt:
    """Read a receipt's file and fill in what was found.

    E-invoices are read exactly and never count as a scan. Photos and PDFs
    are read by AI when it is on; when the month's scans are used up the AI
    still reads them in ``warn`` mode, and not at all in ``enforce`` mode.

    Args:
        receipt: The receipt.
        client: Anthropic client for tests.

    Returns:
        The receipt, now *To review*.
    """
    att = receipt_file(receipt)
    note = ""
    found: Extraction | None = None
    if att is None:
        note = "The file is missing; type the details in."
    else:
        with att.file.open("rb") as fh:
            data = fh.read()
        usage = scan_usage(receipt.company.account)
        blocked = usage.reached and usage.enforced
        use_ai = ai_enabled() and reader.ai_supports(att.name) and not blocked
        try:
            found = reader.read_file(data, att.name, use_ai=use_ai, client=client)
        except reader.ReadError as exc:
            note = str(exc)
            if blocked and ai_enabled():
                note = (
                    "This month's AI scans of your plan are used up, so this receipt was "
                    "kept but not read. Type the details in, or upgrade your plan."
                )
            elif not ai_enabled() and "Not read automatically" in note:
                note = "AI reading is off; type the details in."
    receipt.read_note = note[:300]
    receipt.read_at = timezone.now()
    if found is not None:
        apply_extraction(receipt, found)
    else:
        receipt.read_method = Receipt.ReadMethod.NONE
        receipt.counts_as_scan = False
    receipt.status = Receipt.Status.TO_REVIEW
    receipt.save()
    return receipt


def apply_extraction(receipt: Receipt, found: Extraction) -> None:
    """Copy what was read onto the receipt and add suggestions (not saved).

    Args:
        receipt: The receipt.
        found: What was read.
    """
    receipt.read_method = (
        Receipt.ReadMethod.EINVOICE if found.method == "einvoice" else Receipt.ReadMethod.AI
    )
    receipt.counts_as_scan = found.method == "ai"
    receipt.confidence = found.confidence
    receipt.read_note = found.note
    receipt.supplier_name = found.supplier_name
    receipt.supplier_vat = found.supplier_vat
    receipt.supplier_kvk = found.supplier_kvk
    receipt.supplier_iban = found.supplier_iban
    receipt.number = found.number
    receipt.receipt_date = found.date
    receipt.due_date = found.due_date
    receipt.currency = found.currency or "EUR"
    receipt.total = found.total
    receipt.card_last4 = found.card_last4
    receipt.contact = suggest.find_supplier(
        receipt.company, found.supplier_name, found.supplier_vat, found.supplier_kvk
    )
    lines = [
        {
            "description": ln.description,
            "vat_rate": "" if ln.vat_rate is None else str(ln.vat_rate.normalize()),
            "net": str(ln.net),
            "vat": str(ln.vat),
        }
        for ln in found.lines
    ]
    suggest.fill_lines(receipt.company, receipt.contact, receipt.supplier_name, lines)
    receipt.lines = lines


def read_again(receipt: Receipt, user: User | None = None) -> None:
    """Read an unbooked receipt again (after a failure, or AI was switched on).

    Args:
        receipt: An open receipt.
        user: Who asked.

    Raises:
        ReceiptError: If it is booked or rejected.
    """
    if not receipt.is_open:
        raise ReceiptError("Only receipts that are not booked or rejected can be read again.")
    receipt.status = Receipt.Status.READING
    receipt.read_note = ""
    receipt.save(update_fields=["status", "read_note"])
    ids, account_id = [receipt.pk], receipt.account_id
    user_id = getattr(user, "pk", None)
    transaction.on_commit(lambda: start_reading(ids, account_id, user_id))


def stuck(now: dt.datetime | None = None) -> list[Receipt]:
    """Receipts still *Reading* long after they arrived.

    Args:
        now: Time to compare with.

    Returns:
        The receipts (needs a tenant or platform context).
    """
    now = now or timezone.now()
    return list(
        Receipt.objects.filter(status=Receipt.Status.READING, created_at__lt=now - STUCK_AFTER)
    )


# --- Booking -----------------------------------------------------------------


def _copy_file(receipt: Receipt, target: Model, user: User | None) -> None:
    """Attach the receipt's file to a booked expense or bill as well.

    The stored file is shared (it is kept for 7 years either way); the new
    attachment row makes it show as proof on the expense or bill.

    Args:
        receipt: The receipt.
        target: The expense or bill.
        user: Who booked.
    """
    att = receipt_file(receipt)
    if att is None:
        return
    Attachment.objects.create(
        account_id=receipt.account_id,
        company_id=receipt.company_id,
        content_type=ContentType.objects.get_for_model(target),
        object_id=target.pk,
        file=att.file.name,
        name=att.name,
        mime_type=att.mime_type,
        size=att.size,
        sha256=att.sha256,
        note="From the receipt inbox",
        uploaded_by=user,
    )


def _account(receipt: Receipt, pk: Any) -> LedgerAccount:
    """Load a line's cost account.

    Args:
        receipt: The receipt.
        pk: Account id.

    Returns:
        The account.

    Raises:
        ReceiptError: If it isn't an active account of the company.
    """
    acc = LedgerAccount.objects.filter(company=receipt.company, pk=pk, is_active=True).first()
    if acc is None:
        raise ReceiptError("Pick a cost account on every line.")
    return acc


def _rate(receipt: Receipt, pk: Any) -> TaxRate:
    """Load a line's tax rate.

    Args:
        receipt: The receipt.
        pk: Tax rate id.

    Returns:
        The tax rate.

    Raises:
        ReceiptError: If it isn't a rate of the company.
    """
    rate = TaxRate.objects.filter(company=receipt.company, pk=pk).first()
    if rate is None:
        raise ReceiptError("Pick a VAT rate on every line.")
    return rate


def supplier_contact(receipt: Receipt) -> Contact:
    """The supplier contact for a bill, created when it is new.

    Args:
        receipt: The receipt.

    Returns:
        The contact (marked as supplier).
    """
    contact = receipt.contact or suggest.find_supplier(
        receipt.company, receipt.supplier_name, receipt.supplier_vat, receipt.supplier_kvk
    )
    if contact is None:
        contact = Contact.objects.create(
            account_id=receipt.account_id,
            company=receipt.company,
            name=receipt.supplier_name[:200],
            is_customer=False,
            is_supplier=True,
            vat_number=receipt.supplier_vat[:20],
            kvk_number=receipt.supplier_kvk[:8],
        )
    elif not contact.is_supplier:
        contact.is_supplier = True
        contact.save(update_fields=["is_supplier"])
    return contact


def book(
    receipt: Receipt,
    user: User | None,
    *,
    kind: str = Receipt.BookedAs.EXPENSE,
    paid_from: str = Expense.PaidFrom.BANK,
) -> list[Any]:
    """Book a checked receipt.

    An expense is posted per VAT line (a till receipt with 21% and 9% items
    becomes two expenses); a bill gets one line per VAT line and is
    approved. The receipt's file is attached to each.

    Args:
        receipt: A receipt in *To review*.
        user: Who books.
        kind: ``expense`` (paid at once) or ``bill`` (pay later).
        paid_from: For expenses: company bank, cash or privately.

    Returns:
        The posted expenses, or the approved bill in a list.

    Raises:
        ReceiptError: If checks fail or it isn't open.
    """
    if receipt.status != Receipt.Status.TO_REVIEW:
        raise ReceiptError("Only receipts waiting for review can be booked.")
    results = checks.run(receipt)
    if not checks.can_book(results):
        first = next(c for c in results if c.level == "error")
        raise ReceiptError(first.message)
    booked: list[Any] = []
    try:
        with transaction.atomic():
            if kind == Receipt.BookedAs.BILL:
                booked.append(_book_bill(receipt, user))
            else:
                booked.extend(_book_expenses(receipt, user, paid_from))
            for obj in booked:
                _copy_file(receipt, obj, user)
            receipt.status = Receipt.Status.BOOKED
            receipt.booked_as = kind
            receipt.booked_at = timezone.now()
            receipt.booked_by = user
            receipt.save()
            audit.record(
                "receipt.book",
                obj=receipt,
                summary=f"Booked receipt {receipt} as {len(booked)} {kind}(s)",
            )
    except (PostingError, ValidationError) as exc:
        raise ReceiptError(str(exc)) from exc
    return booked


def _book_expenses(receipt: Receipt, user: User | None, paid_from: str) -> list[Model]:
    """Post one expense per VAT line.

    Args:
        receipt: The receipt.
        user: Who books.
        paid_from: How it was paid.

    Returns:
        The expenses.
    """
    out: list[Model] = []
    for line in receipt.lines:
        gross = checks.dec(line.get("net")) + checks.dec(line.get("vat"))
        if not gross:
            continue
        if gross < 0:
            raise ReceiptError("A refund can't be booked as an expense; book it as a bill.")
        expense = Expense(
            company=receipt.company,
            user=user,
            date=receipt.receipt_date,  # type: ignore[misc]  # checks require a date
            merchant=receipt.supplier_name[:200],
            description=(line.get("description") or receipt.supplier_name)[:300],
            expense_account=_account(receipt, line.get("account")),
            tax_rate=_rate(receipt, line.get("tax_rate")),
            gross_amount=gross,
            paid_from=paid_from,
            receipt=receipt,
        )
        out.append(post_expense(expense, user, printed_vat=checks.dec(line.get("vat"))))
    if not out:
        raise ReceiptError("There is nothing to book: every line is zero.")
    return out


def _book_bill(receipt: Receipt, user: User | None) -> Bill:
    """Create and approve a bill from the receipt.

    Args:
        receipt: The receipt.
        user: Who books.

    Returns:
        The approved bill.

    Raises:
        ReceiptError: If the supplier's invoice number was entered before.
    """
    contact = supplier_contact(receipt)
    reference = (receipt.number or f"RCPT-{receipt.pk}")[:60]
    if Bill.objects.filter(
        company=receipt.company, contact=contact, supplier_reference=reference
    ).exists():
        raise ReceiptError(f"A bill {reference} from {contact} was entered before.")
    bill = Bill.objects.create(
        account_id=receipt.account_id,
        company=receipt.company,
        contact=contact,
        supplier_reference=reference,
        bill_date=receipt.receipt_date,  # type: ignore[misc]  # checks require a date
        due_date=receipt.due_date,
        notes="Booked from the receipt inbox.",
    )
    for i, line in enumerate(receipt.lines):
        bill_line = BillLine(
            bill=bill,
            position=i,
            description=(line.get("description") or receipt.supplier_name)[:300],
            expense_account=_account(receipt, line.get("account")),
            tax_rate=_rate(receipt, line.get("tax_rate")),
            net_amount=checks.dec(line.get("net")),
        )
        bill_line.printed_vat = checks.dec(line.get("vat"))
        bill_line.save()
    receipt.contact = contact
    receipt.bill = bill
    return approve_bill(bill, user)


def reject(receipt: Receipt, user: User | None, reason: str) -> Receipt:
    """Take a receipt out of the inbox without booking it. The file is kept.

    Args:
        receipt: An open receipt.
        user: Who rejects.
        reason: Why (private purchase, duplicate, not a receipt).

    Returns:
        The receipt.

    Raises:
        ReceiptError: If it was booked already.
    """
    if not receipt.is_open:
        raise ReceiptError("This receipt was already booked or rejected.")
    receipt.status = Receipt.Status.REJECTED
    receipt.reject_reason = (reason or "Rejected")[:200]
    receipt.rejected_at = timezone.now()
    receipt.save(update_fields=["status", "reject_reason", "rejected_at"])
    audit.record("receipt.reject", obj=receipt, summary=f"Rejected receipt {receipt}: {reason}")
    return receipt


def not_duplicate(receipt: Receipt, user: User | None) -> Receipt:
    """Record that a possible duplicate is a different receipt.

    Args:
        receipt: The receipt.
        user: Who confirmed.

    Returns:
        The receipt.
    """
    receipt.duplicate_ok = True
    receipt.save(update_fields=["duplicate_ok"])
    audit.record("receipt.not_duplicate", obj=receipt, summary=f"{receipt} is not a duplicate")
    return receipt
