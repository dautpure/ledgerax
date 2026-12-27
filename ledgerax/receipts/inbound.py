"""Receipts by e-mail: one hidden mailbox, one placeholder address per company.

Nobody signs in to a mailbox. Every company has a label, and mail to
``receipts+<label>@<domain>`` is filed in that company's receipt inbox. The
label ends in the account id and a random part (``acme-1k7q2mz``: account
``1``, random ``k7q2mz``), so a mail is filed inside that account's ordinary
row-level security, without a platform bypass, like the public quote link.

:func:`ingest` is the only way in. The signed web endpoint
(:mod:`ledgerax.receipts.webhook`), the test button and
``manage.py ingest_email`` all call it. It never books anything: each usable
attachment becomes a receipt *To review*, read like an uploaded one.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parseaddr
from pathlib import PurePosixPath
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from ledgerax.attachments import services as attachments
from ledgerax.core import audit
from ledgerax.core.rls import tenant_context
from ledgerax.crm.models import Contact
from ledgerax.receipts import services, ubl
from ledgerax.receipts.models import InboundAddress, InboundEmail, Receipt
from ledgerax.tenancy.models import AccountUser, Company, Membership

#: The mailbox name in front of the ``+``.
MAILBOX = "receipts"
#: Characters of the random part: no 0/o or 1/l, so it can be typed over.
_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
_RANDOM_LENGTH = 6
_LABEL = re.compile(rf"^(?:[a-z0-9-]+-)?([0-9a-z]{{1,12}})([{_ALPHABET}]{{{_RANDOM_LENGTH}}})$")

#: Attachments that can be a receipt.
ACCEPTED = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".xml")
#: Extension for attachments that arrive without a usable file name.
_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "application/xml": ".xml",
    "text/xml": ".xml",
}
#: Images smaller than this are logos and icons, never a readable receipt.
SMALL_IMAGE = 15 * 1024
#: Pictures shown inside the text (signatures) are skipped up to this size;
#: phones also put real photos inside the text, but those are far larger.
SMALL_INLINE_IMAGE = 100 * 1024
#: Attachments used per mail, and receipts taken in by mail per company per day.
MAX_PER_MAIL = 30
MAX_PER_DAY = 200


@dataclass(frozen=True)
class MailFile:
    """An attachment that can become a receipt.

    Attributes:
        name: File name.
        data: The bytes.
    """

    name: str
    data: bytes


@dataclass
class ParsedMail:
    """What is used from an e-mail.

    Attributes:
        key: Hash that is the same when the same mail is delivered again.
        sender: Address it says it is from, in lower case.
        sender_name: Name next to the address.
        subject: Subject line.
        files: Attachments that can be receipts.
        skipped: Other attachments, with the reason.
    """

    key: str
    sender: str
    sender_name: str
    subject: str
    files: list[MailFile] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)


# --- Addresses ---------------------------------------------------------------


def _base36(number: int) -> str:
    """Write a positive number with digits and letters.

    Args:
        number: The number.

    Returns:
        Its base-36 form, readable by ``int(text, 36)``.
    """
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while number:
        number, rest = divmod(number, 36)
        out = digits[rest] + out
    return out or "0"


def new_label(company: Company) -> str:
    """Make a label for a company that can't be guessed.

    Args:
        company: The company.

    Returns:
        E.g. ``acme-1k7q2mz``.
    """
    name = slugify(company.name)[:24].strip("-") or "company"
    random = "".join(secrets.choice(_ALPHABET) for _ in range(_RANDOM_LENGTH))
    return f"{name}-{_base36(company.account_id)}{random}"


def enabled() -> bool:
    """Whether this installation shows e-mail addresses for receipts.

    Returns:
        True when a mail domain is set.
    """
    return bool(settings.LEDGERAX_INBOUND_EMAIL_DOMAIN)


def connected() -> bool:
    """Whether real mail arrives here.

    Returns:
        True when a mail receiver shares the signing secret.
    """
    return enabled() and bool(settings.LEDGERAX_INBOUND_EMAIL_SECRET)


def address_for(company: Company) -> InboundAddress:
    """The company's address, made the first time it is needed.

    Args:
        company: The company.

    Returns:
        The address record.
    """
    found, _ = InboundAddress.objects.get_or_create(
        company=company,
        defaults={"account_id": company.account_id, "label": new_label(company)},
    )
    return found


def full_address(address: InboundAddress) -> str:
    """The e-mail address to show.

    Args:
        address: The address record.

    Returns:
        E.g. ``receipts+acme-1k7q2mz@in.ledgerax.com``.
    """
    return f"{MAILBOX}+{address.label}@{settings.LEDGERAX_INBOUND_EMAIL_DOMAIN}"


def replace_address(company: Company) -> InboundAddress:
    """Give the company a new address; the old one stops working at once.

    Args:
        company: The company.

    Returns:
        The address record with its new label.
    """
    address = address_for(company)
    address.label = new_label(company)
    address.save()
    return address


def label_from(recipient: str) -> str | None:
    """Take the label out of a recipient address.

    Args:
        recipient: E.g. ``Receipts <receipts+acme-1k7q2mz@in.ledgerax.com>``.

    Returns:
        The label in lower case, or None when the mail isn't for this mailbox.
    """
    mailbox, _, domain = parseaddr(recipient)[1].lower().rpartition("@")
    name, plus, label = mailbox.partition("+")
    if name != MAILBOX or not plus or domain != settings.LEDGERAX_INBOUND_EMAIL_DOMAIN.lower():
        return None
    return label if _LABEL.match(label) else None


def account_in(label: str) -> int | None:
    """The account id inside a label.

    Args:
        label: The label.

    Returns:
        The id, or None when the label is not well formed. That the id exists
        says nothing: the whole label must match a stored address.
    """
    hit = _LABEL.match(label)
    account_id = int(hit.group(1), 36) if hit else 0
    return account_id if 0 < account_id < 2**63 else None


# --- Reading the mail --------------------------------------------------------


def _file_name(part: EmailMessage, number: int) -> str:
    """A usable file name for an attachment.

    Args:
        part: The MIME part.
        number: Its position, for attachments without a name.

    Returns:
        A name without folders, with an extension when the type is known.
    """
    name = PurePosixPath((part.get_filename() or "").replace("\\", "/")).name
    name = "".join(c for c in name if c.isprintable()).strip()
    known = _EXTENSIONS.get(part.get_content_type(), "")
    if not name:
        return f"attachment-{number}{known}"
    if known and PurePosixPath(name).suffix.lower() not in attachments.FILE_TYPES:
        name += known
    return name[-200:]


def _why_skip(part: EmailMessage, name: str, data: bytes) -> str:
    """Why an attachment is not a receipt.

    Args:
        part: The MIME part.
        name: Its file name.
        data: Its bytes.

    Returns:
        The reason, or an empty text when it can be used.
    """
    if PurePosixPath(name).suffix.lower() not in ACCEPTED:
        return "Not a PDF, photo or e-invoice"
    if part.get_content_maintype() == "image":
        inline = bool(part["Content-ID"]) and part.get_content_disposition() != "attachment"
        if len(data) < (SMALL_INLINE_IMAGE if inline else SMALL_IMAGE):
            return "Small picture, such as a logo"
    try:
        attachments.check_file(SimpleUploadedFile(name, data))
    except ValidationError as exc:
        return " ".join(exc.messages).removeprefix(f"{name}: ").capitalize()
    if name.lower().endswith(".xml") and ubl.read(data, name) is None:
        return "XML file that is not an e-invoice"
    return ""


def _header(message: EmailMessage, name: str) -> str:
    """Read a header as one line of plain text.

    Args:
        message: The mail.
        name: Header name.

    Returns:
        The text; empty when missing or unreadable.
    """
    try:
        value = str(message[name] or "")
    except (ValueError, IndexError, AttributeError):
        return ""  # malformed headers in junk mail
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())


def parse(raw: bytes) -> ParsedMail:
    """Take the sender, subject and usable attachments out of a raw mail.

    Mails forwarded as an attachment are opened too.

    Args:
        raw: The mail as sent (MIME).

    Returns:
        What is used from it.
    """
    message = BytesParser(policy=policy.default).parsebytes(raw)
    assert isinstance(message, EmailMessage)  # noqa: S101 - guaranteed by policy.default
    name, address = parseaddr(_header(message, "From"))
    message_id = _header(message, "Message-ID")
    out = ParsedMail(
        key=hashlib.sha256(message_id.encode() if message_id else raw).hexdigest(),
        sender=address.lower()[:254],
        sender_name=name[:200],
        subject=_header(message, "Subject")[:250],
    )
    seen: set[str] = set()
    for number, part in enumerate(message.walk(), 1):
        if part.is_multipart():
            continue
        is_text = part.get_content_type() in ("text/plain", "text/html")
        if is_text and not part.get_filename():
            continue
        data = part.get_payload(decode=True)
        if not isinstance(data, bytes):
            continue
        file_name = _file_name(part, number)
        digest = hashlib.sha256(data).hexdigest()
        reason = "Attached twice" if digest in seen else _why_skip(part, file_name, data)
        if not reason and len(out.files) >= MAX_PER_MAIL:
            reason = f"More than {MAX_PER_MAIL} files in one mail"
        seen.add(digest)
        if reason:
            out.skipped.append({"name": file_name, "reason": reason})
        else:
            out.files.append(MailFile(file_name, data))
    return out


# --- Filing it ---------------------------------------------------------------


def is_known_sender(company: Company, sender: str) -> bool:
    """Whether a mail address belongs to the company's people or contacts.

    Args:
        company: The company.
        sender: Address in lower case.

    Returns:
        True for users who can see the company, and its customers and suppliers.
    """
    if not sender:
        return False
    return (
        Membership.objects.filter(company=company, user__email__iexact=sender).exists()
        or AccountUser.objects.filter(
            account_id=company.account_id, is_admin=True, user__email__iexact=sender
        ).exists()
        or Contact.objects.filter(company=company)
        .filter(Q(email__iexact=sender) | Q(people__email__iexact=sender))
        .exists()
    )


def ingest(raw: bytes, recipients: Iterable[str], *, is_test: bool = False) -> list[InboundEmail]:
    """File a mail in the inbox of every company it was sent to.

    Args:
        raw: The mail as sent (MIME).
        recipients: Addresses it was delivered to (from the mail server, not
            from the mail's own *To* line, which misses BCC and forwards).
        is_test: Made with the test button.

    Returns:
        One record per company that had not received this mail before. Empty
        when no address is known, which is not an error: nobody is told whether
        an address exists.
    """
    labels = {label for r in recipients if (label := label_from(r))}
    if not labels:
        return []
    mail = parse(raw)
    out = []
    for label in sorted(labels):
        account_id = account_in(label)
        if account_id is None:
            continue
        with tenant_context(account_id):
            address = (
                InboundAddress.objects.select_related("company")
                .filter(account_id=account_id, label=label)
                .first()
            )
            if address is not None:
                record = _file(address.company, mail, is_test=is_test)
                if record is not None:
                    out.append(record)
    return out


def _file(company: Company, mail: ParsedMail, *, is_test: bool) -> InboundEmail | None:
    """Record a mail and add its attachments to one company's inbox.

    Args:
        company: The company.
        mail: The parsed mail.
        is_test: Made with the test button.

    Returns:
        The record, or None when this mail was handled before.
    """
    skipped: list[dict[str, Any]] = list(mail.skipped)
    with transaction.atomic():
        record, created = InboundEmail.objects.get_or_create(
            company=company,
            message_key=mail.key,
            defaults={
                "account_id": company.account_id,
                "sender": mail.sender,
                "sender_name": mail.sender_name,
                "subject": mail.subject,
                "known_sender": is_known_sender(company, mail.sender),
                "is_test": is_test,
            },
        )
        if not created:
            return None
        since = timezone.now() - dt.timedelta(days=1)
        today = Receipt.objects.filter(
            company=company, source=Receipt.Source.EMAIL, created_at__gte=since
        ).count()
        room = max(0, MAX_PER_DAY - today)
        files, over = mail.files[:room], mail.files[room:]
        skipped += [
            {"name": f.name, "reason": f"More than {MAX_PER_DAY} receipts by e-mail in a day"}
            for f in over
        ]
        for start in range(0, len(files), attachments.MAX_FILES):
            batch = files[start : start + attachments.MAX_FILES]
            services.add_files(
                company,
                [SimpleUploadedFile(f.name, f.data) for f in batch],
                None,
                Receipt.Source.EMAIL,
                inbound_email=record,
            )
        record.files_added = len(files)
        record.skipped = skipped
        record.save(update_fields=["files_added", "skipped"])
        audit.record(
            "receipt.email_in",
            obj=record,
            summary=f"Email-in for {company} from {mail.sender or 'unknown'}: "
            f"{len(files)} receipt(s) added",
        )
    return record


def read_now(records: Iterable[InboundEmail]) -> None:
    """Read the receipts of ingested mails before returning.

    For commands, which end before the background reader has finished.

    Args:
        records: Result of :func:`ingest`.
    """
    for record in records:
        with tenant_context(record.account_id):
            for receipt in record.receipts.filter(status=Receipt.Status.READING):  # type: ignore[attr-defined]
                services.read_receipt(receipt)
