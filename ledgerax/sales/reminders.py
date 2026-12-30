"""Payment reminders for overdue invoices: which tone, and the text in Dutch or English.

This module only writes the text. The user e-mails it from Ledgerax
(:mod:`ledgerax.outbox`), or sends it themselves and then records that. Nothing
is sent without their click. The texts promise
no collection costs or interest: for consumers those need a formal letter with
fixed wording and amounts, which this is not.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING
from urllib.parse import quote

from django.db.models import Prefetch
from django.utils import timezone

from ledgerax.bank.services import invoice_open_amount
from ledgerax.core import audit
from ledgerax.sales.models import Invoice, InvoiceReminder
from ledgerax.sales.payment_qr import awaits_payment, is_valid_iban, payment_qr
from ledgerax.sales.texts import format_amount, format_date
from ledgerax.tenancy.models import Company
from ledgerax.web.templatetags.ui import iban as format_iban

if TYPE_CHECKING:
    from ledgerax.users.models import User

Level = InvoiceReminder.Level
Status = InvoiceReminder.Status

#: Days overdue from which the second reminder and the final notice are suggested.
SECOND_FROM = 14
FINAL_FROM = 30
#: Days the customer gets to pay, per level.
DAYS_TO_PAY = {Level.FIRST: 7, Level.SECOND: 7, Level.FINAL: 7}

#: Level -> (Dutch, English) subject.
_SUBJECTS = {
    Level.FIRST: (
        "Herinnering: factuur {number}",
        "Reminder: invoice {number}",
    ),
    Level.SECOND: (
        "Tweede herinnering: factuur {number}",
        "Second reminder: invoice {number}",
    ),
    Level.FINAL: (
        "Laatste aanmaning: factuur {number}",
        "Final notice: invoice {number}",
    ),
}

#: Level -> (Dutch, English) opening of the text.
_OPENINGS = {
    Level.FIRST: (
        "Misschien is het aan uw aandacht ontsnapt: factuur {number} van {date} staat nog open. "
        "De betaaldatum was {due}. Wilt u {amount} uiterlijk {pay_by} overmaken?",
        "This may have slipped your attention: invoice {number} of {date} is still open. "
        "It was due on {due}. Could you please pay {amount} by {pay_by}?",
    ),
    Level.SECOND: (
        "Factuur {number} van {date} is nog niet betaald{earlier}. De betaaldatum was {due}, "
        "{days} dagen geleden. Wij verzoeken u {amount} uiterlijk {pay_by} te betalen.",
        "Invoice {number} of {date} has not been paid yet{earlier}. It was due on {due}, "
        "{days} days ago. Please pay {amount} by {pay_by} at the latest.",
    ),
    Level.FINAL: (
        "Factuur {number} van {date} is nog steeds niet betaald{earlier}. De betaaldatum was "
        "{due}, {days} dagen geleden. Dit is onze laatste aanmaning: betaal {amount} uiterlijk "
        "{pay_by}. Ontvangen wij uw betaling niet op tijd, dan beraden wij ons op verdere "
        "stappen.",
        "Invoice {number} of {date} is still unpaid{earlier}. It was due on {due}, {days} days "
        "ago. This is our final notice: please pay {amount} by {pay_by}. If we don't receive "
        "your payment in time, we will consider further steps.",
    ),
}

#: Added when an earlier reminder was marked sent.
_EARLIER = (", ondanks onze eerdere herinnering", ", despite our earlier reminder")

_PAY_TO = (
    "U kunt betalen op {iban} ten name van {name}, onder vermelding van {number}.",
    "You can pay to {iban} in the name of {name}, quoting {number}.",
)
_PAY_WITHOUT_IBAN = (
    "De betaalgegevens staan op de factuur. Vermeld bij uw betaling {number}.",
    "You find the payment details on the invoice. Please quote {number}.",
)
_QR = (
    "Of scan de QR-code op de factuur met uw bankapp.",
    "Or scan the QR code on the invoice with your banking app.",
)
_CLOSING = {
    Level.FIRST: (
        "Heeft u al betaald? Dan kunt u dit bericht als niet verzonden beschouwen. Vragen over "
        "de factuur? Laat het ons weten.",
        "Have you already paid? Then please ignore this message. Any questions about the "
        "invoice? Let us know.",
    ),
    Level.SECOND: (
        "Is er een reden waarom u niet betaalt, of heeft u al betaald? Neem dan contact met ons "
        "op.",
        "Is there a reason why you haven't paid, or have you already paid? Then please contact us.",
    ),
    Level.FINAL: (
        "Lukt betalen niet in één keer, of bent u het niet eens met de factuur? Neem dan vóór "
        "die datum contact met ons op.",
        "If you can't pay the full amount at once, or don't agree with the invoice, please "
        "contact us before that date.",
    ),
}
_GREETING = ("Beste {name},", "Dear {name},")
_SIGN_OFF = ("Met vriendelijke groet,", "Kind regards,")


def suggested_level(days_overdue: int, sent: Sequence[int] = ()) -> InvoiceReminder.Level:
    """Which reminder fits an overdue invoice.

    Args:
        days_overdue: Days since the due date.
        sent: Levels of the reminders already sent.

    Returns:
        First up to 13 days, second from 14, final from 30; and always firmer
        than what was sent before, up to the final notice.
    """
    if days_overdue >= FINAL_FROM:
        level = Level.FINAL
    elif days_overdue >= SECOND_FROM:
        level = Level.SECOND
    else:
        level = Level.FIRST
    after = max(sent, default=0) + 1
    return Level(min(max(level, after), Level.FINAL))


@dataclass
class Draft:
    """A reminder ready to copy or mail.

    Attributes:
        invoice: The overdue invoice.
        level: How firm it is.
        language: ``nl`` or ``en``.
        amount: What is still open.
        days_overdue: Days since the due date.
        subject: E-mail subject.
        body: E-mail text.
        history: Earlier reminders, latest first.
    """

    invoice: Invoice
    level: InvoiceReminder.Level
    language: str
    amount: Decimal
    days_overdue: int
    subject: str
    body: str
    history: list[InvoiceReminder] = field(default_factory=list)

    @property
    def mailto(self) -> str:
        """Link that opens the text in the user's own mail program."""
        return mailto(self.invoice.contact.email, self.subject, self.body)

    @property
    def has_iban(self) -> bool:
        """False when the text can't name the seller's bank account."""
        return is_valid_iban(self.invoice.company.iban)


def mailto(address: str, subject: str, body: str) -> str:
    """Build a ``mailto:`` link.

    Args:
        address: Recipient; may be empty.
        subject: Subject.
        body: Text.

    Returns:
        The link.
    """
    text = body.replace("\r\n", "\n").replace("\n", "\r\n")
    return f"mailto:{quote(address, safe='@')}?subject={quote(subject)}&body={quote(text)}"


def draft(
    invoice: Invoice,
    level: int | None = None,
    language: str = "",
    today: dt.date | None = None,
) -> Draft:
    """Write the reminder for an overdue invoice.

    Args:
        invoice: An overdue invoice.
        level: The tone; the suggested one when empty.
        language: ``nl`` or ``en``; the invoice's language when empty.
        today: Reference date (defaults to today).

    Returns:
        The draft.
    """
    today = today or timezone.localdate()
    history = list(invoice.reminders.all())
    sent = [r.level for r in history if r.status == Status.SENT]
    due = invoice.due_date or invoice.issue_date
    days = (today - due).days
    chosen = Level(level) if level in Level.values else suggested_level(days, sent)
    language = language or invoice.language
    side = 0 if language == "nl" else 1
    amount = invoice_open_amount(invoice)
    company = invoice.company
    values = {
        "number": invoice.number,
        "date": format_date(invoice.issue_date, language),
        "due": format_date(due, language),
        "amount": format_amount(amount, language),
        "pay_by": format_date(today + dt.timedelta(days=DAYS_TO_PAY[chosen]), language),
        "days": str(days),
        "earlier": _EARLIER[side] if sent else "",
        "iban": format_iban(company.iban),
        "name": company.name,
    }
    paragraphs = [
        _GREETING[side].format(name=invoice.contact.name),
        _OPENINGS[chosen][side].format(**values),
    ]
    pay = (_PAY_TO if is_valid_iban(company.iban) else _PAY_WITHOUT_IBAN)[side].format(**values)
    if payment_qr(invoice) is not None:
        pay = f"{pay} {_QR[side]}"
    paragraphs += [pay, _CLOSING[chosen][side], f"{_SIGN_OFF[side]}\n{company.name}"]
    subject = _SUBJECTS[chosen][side].format(number=invoice.number)
    return Draft(invoice, chosen, language, amount, days, subject, "\n\n".join(paragraphs), history)


def overdue_invoices(company: Company, today: dt.date | None = None) -> list[Invoice]:
    """Open invoices past their due date, longest overdue first.

    Args:
        company: The seller.
        today: Reference date (defaults to today).

    Returns:
        The invoices, with their reminders loaded.
    """
    today = today or timezone.localdate()
    found = (
        Invoice.objects.filter(
            company=company,
            kind=Invoice.Kind.INVOICE,
            status=Invoice.Status.OPEN,
            due_date__lt=today,
        )
        .select_related("contact", "company")
        .prefetch_related(
            Prefetch("reminders", InvoiceReminder.objects.select_related("created_by"))
        )
        .order_by("due_date", "id")
    )
    return [i for i in found if invoice_open_amount(i) > 0]


def can_remind(invoice: Invoice, today: dt.date | None = None) -> bool:
    """Whether a reminder makes sense: final, unpaid and past its due date.

    Args:
        invoice: An invoice or credit note.
        today: Reference date (defaults to today).

    Returns:
        True for an overdue invoice.
    """
    today = today or timezone.localdate()
    late = invoice.due_date is not None and invoice.due_date < today
    return awaits_payment(invoice) and late and invoice_open_amount(invoice) > 0


def record(
    reminder: Draft,
    status: str,
    user: User | None = None,
    *,
    subject: str = "",
    body: str = "",
) -> InvoiceReminder:
    """Put a reminder on the invoice's timeline and in the activity log.

    Args:
        reminder: The draft.
        status: Drafted or sent.
        user: Who did it.
        subject: The subject as the user changed it; empty keeps the draft's.
        body: The text as the user changed it; empty keeps the draft's.

    Returns:
        The saved reminder.
    """
    invoice = reminder.invoice
    row = InvoiceReminder.objects.create(
        account_id=invoice.account_id,
        invoice=invoice,
        level=reminder.level,
        status=Status(status),
        language=reminder.language,
        subject=subject or reminder.subject,
        body=body or reminder.body,
        amount=reminder.amount,
        created_by=user,
    )
    audit.record(
        "invoice.reminder",
        obj=invoice,
        summary=f"{row.get_level_display()} {row.get_status_display().lower()} for {invoice}",
        changes={"level": row.level, "status": row.status, "amount": str(row.amount)},
    )
    return row


def remove(row: InvoiceReminder) -> None:
    """Take back a reminder that was recorded by mistake; the activity log keeps both.

    Args:
        row: The reminder.
    """
    audit.record(
        "invoice.reminder_removed",
        obj=row.invoice,
        summary=f"Removed “{row.get_level_display()} {row.get_status_display().lower()}” "
        f"from {row.invoice}",
    )
    row.delete()
