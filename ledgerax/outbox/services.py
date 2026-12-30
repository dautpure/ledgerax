"""Sending an invoice, quote or reminder to a customer, and what happened to it.

Nothing here runs by itself: :func:`send` is only called when a user clicks
Send. The message is saved before it goes out, so a crash can't hide it.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from email.headerregistry import Address
from email.utils import parseaddr
from typing import TYPE_CHECKING

from botocore.exceptions import ClientError
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from ledgerax.core import audit
from ledgerax.core.ses import TrackedMessage
from ledgerax.outbox.models import WENT_OUT, SentMail
from ledgerax.outbox.texts import invoice_message, quote_message
from ledgerax.quotes.models import Quote
from ledgerax.sales import reminders
from ledgerax.sales.models import Invoice
from ledgerax.sales.pdf import file_name, invoice_pdf
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

logger = logging.getLogger(__name__)

Kind = SentMail.Kind
Status = SentMail.Status


class SendError(ValueError):
    """The e-mail can't be sent; the message is shown to the user."""


@dataclass
class Draft:
    """An e-mail ready for the user to check.

    Attributes:
        kind: What it is for.
        document: The invoice, credit note or quote.
        language: ``nl`` or ``en``.
        subject: Suggested subject.
        body: Suggested text.
        link: The quote's web link, which the text must keep.
        reminder: The reminder it carries.
    """

    kind: SentMail.Kind
    document: Invoice | Quote
    language: str
    subject: str
    body: str
    link: str = ""
    reminder: reminders.Draft | None = None

    @property
    def company(self) -> Company:
        """The sender."""
        return self.document.company

    @property
    def attachment_name(self) -> str:
        """Name of the PDF that goes with it; a quote has a link instead."""
        return file_name(self.document) if isinstance(self.document, Invoice) else ""


def connected() -> bool:
    """Whether this environment has a mail service for customer e-mail.

    Returns:
        False hides the Send by e-mail buttons.
    """
    return bool(settings.LEDGERAX_CUSTOMER_EMAIL_BACKEND)


def draft_invoice(invoice: Invoice, language: str = "") -> Draft:
    """Write the e-mail with an invoice or credit note.

    Args:
        invoice: The document.
        language: ``nl`` or ``en``; the document's own language when empty.

    Returns:
        The draft.
    """
    language = language or invoice.language
    subject, body = invoice_message(invoice, language)
    kind = Kind.CREDIT_NOTE if invoice.is_credit_note else Kind.INVOICE
    return Draft(kind, invoice, language, subject[:200], body)


def draft_quote(quote: Quote, link: str, language: str = "") -> Draft:
    """Write the e-mail with a quote's link.

    Args:
        quote: A sent quote.
        link: The customer's web link.
        language: ``nl`` or ``en``; the customer's language when empty.

    Returns:
        The draft.
    """
    language = language or quote.contact.document_language
    subject, body = quote_message(quote, link, language)
    return Draft(Kind.QUOTE, quote, language, subject[:200], body, link=link)


def draft_reminder(reminder: reminders.Draft) -> Draft:
    """Turn a payment reminder into an e-mail.

    Args:
        reminder: The reminder.

    Returns:
        The draft.
    """
    return Draft(
        Kind.REMINDER,
        reminder.invoice,
        reminder.language,
        reminder.subject,
        reminder.body,
        reminder=reminder,
    )


def why_not(draft: Draft) -> str:
    """Why an e-mail can't be sent right now.

    Args:
        draft: The e-mail.

    Returns:
        The reason for the user; empty when it can be sent.
    """
    doc = draft.document
    if not connected():
        return "Sending e-mail isn't connected in this environment."
    if doc.company.account.is_demo and not settings.LEDGERAX_EMAIL_REDIRECT_TO:
        return "A demo company can't e-mail real addresses."
    if isinstance(doc, Quote):
        return "" if doc.is_open else f"{doc} is not waiting for an answer."
    if doc.is_draft:
        return "Finalise the invoice first. A draft isn't a valid invoice."
    if draft.reminder is not None and not reminders.can_remind(doc):
        return f"{doc} isn't overdue any more."
    return ""


def reply_address(company: Company, user: User) -> str:
    """The mailbox customers' answers go to.

    Args:
        company: The sender.
        user: Who sends the e-mail.

    Returns:
        The company's e-mail address, or the user's own when it has none.
    """
    return company.email or user.email


def _from(company: Company) -> str:
    """The From header: the company's name with Ledgerax's address.

    Args:
        company: The sender.

    Returns:
        E.g. ``"Acme B.V." <mail@ledgerax.com>``.
    """
    name = " ".join(company.name.split())
    return str(Address(name, addr_spec=parseaddr(settings.LEDGERAX_CUSTOMER_EMAIL_FROM)[1]))


def _check_limit(company: Company) -> None:
    """Stop an account that sends unusually much, to protect everyone's deliverability.

    Args:
        company: The sender.

    Raises:
        SendError: When the account reached its limit.
    """
    since = timezone.now() - dt.timedelta(days=1)
    limit = settings.LEDGERAX_CUSTOMER_EMAILS_PER_DAY
    used = SentMail.objects.filter(account_id=company.account_id, created_at__gte=since).count()
    if used >= limit:
        raise SendError(
            f"You reached the limit of {limit} e-mails in 24 hours. Try again later, or ask "
            "support to raise it."
        )


def _refusal(exc: ClientError) -> str:
    """Explain why Amazon SES didn't take a message.

    Args:
        exc: The error.

    Returns:
        A sentence for the user; the technical reason goes to the log.
    """
    code = exc.response.get("Error", {}).get("Code", "")
    if code in {"TooManyRequestsException", "LimitExceededException"}:
        return "The mail service is busy. The e-mail was not sent; try again in a few minutes."
    return "The mail service refused the e-mail, so it was not sent. Please contact support."


def _deliver(mail: SentMail, pdf: bytes | None) -> None:
    """Hand a saved e-mail to the mail service and note the outcome.

    Args:
        mail: The e-mail.
        pdf: The attachment.
    """
    message = TrackedMessage(
        mail.subject,
        mail.body,
        _from(mail.company),
        [mail.to],
        cc=[a for a in mail.cc.split(", ") if a],
        bcc=[mail.copy_to] if mail.copy_to else [],
        reply_to=[mail.reply_to],
        tags={"account": str(mail.account_id), "mail": str(mail.pk)},
    )
    if pdf is not None:
        message.attach(mail.attachment_name, pdf, "application/pdf")
    try:
        message.send(using="customers")
    except ClientError as exc:
        logger.warning("Customer mail %s refused: %s", mail.pk, exc)
        mail.status, mail.problem = Status.FAILED, _refusal(exc)
    except Exception:
        # The answer got lost, so it may have gone out. A delivery report corrects this.
        logger.exception("Customer mail %s: no answer", mail.pk)
        mail.status = Status.FAILED
        mail.problem = (
            "The mail service didn't answer, so we don't know whether the e-mail went out. "
            "Ask the customer before you send it again."
        )
    else:
        mail.status, mail.provider_id = Status.SENT, message.provider_id
    # A delivery report can be faster than we are: don't overwrite it.
    SentMail.objects.filter(pk=mail.pk, status=Status.SENDING).update(
        status=mail.status, problem=mail.problem
    )
    if mail.provider_id:
        SentMail.objects.filter(pk=mail.pk).update(provider_id=mail.provider_id)
    mail.refresh_from_db()


def send(
    draft: Draft,
    *,
    to: str,
    subject: str,
    body: str,
    user: User,
    key: uuid.UUID,
    cc: Sequence[str] = (),
    copy_to_me: bool = False,
) -> SentMail:
    """E-mail a document to a customer.

    Args:
        draft: What to send.
        to: The recipient.
        subject: The subject as the user left it.
        body: The text as the user left it.
        user: Who clicked Send.
        key: The form's key; the same key never sends twice.
        cc: Others who get a copy.
        copy_to_me: Send the user a blind copy.

    Returns:
        The e-mail with its outcome; check its status.

    Raises:
        SendError: If it may not be sent; nothing was sent then.
    """
    company = draft.company
    earlier = SentMail.objects.filter(account_id=company.account_id, key=key).first()
    if earlier is not None:
        return earlier
    reason = why_not(draft)
    if reason:
        raise SendError(reason)
    if draft.link and draft.link not in body:
        raise SendError("Keep the link in the text: the customer needs it to read the quote.")
    _check_limit(company)
    doc = draft.document
    # Made first: if this fails, nothing is recorded as sent.
    pdf = invoice_pdf(doc) if isinstance(doc, Invoice) else None
    try:
        with transaction.atomic():
            mail = SentMail.objects.create(
                account_id=company.account_id,
                company=company,
                kind=draft.kind,
                invoice=doc if isinstance(doc, Invoice) else None,
                quote=doc if isinstance(doc, Quote) else None,
                to=to,
                cc=", ".join(cc),
                copy_to=user.email if copy_to_me else "",
                reply_to=reply_address(company, user),
                subject=subject,
                body=body,
                attachment_name=draft.attachment_name,
                key=key,
                sent_by=user,
            )
    except IntegrityError:  # a double click: the other request is sending it
        return SentMail.objects.get(account_id=company.account_id, key=key)
    _deliver(mail, pdf)
    if draft.reminder is not None and mail.status in WENT_OUT:
        mail.reminder = reminders.record(
            draft.reminder, reminders.Status.SENT, user, subject=subject, body=body
        )
        mail.save(update_fields=["reminder"])
    went = "Could not e-mail" if mail.status == Status.FAILED else "E-mailed"
    what = f"{mail.get_kind_display().lower()} for {doc}" if draft.reminder else str(doc)
    audit.record(
        f"{'quote' if isinstance(doc, Quote) else 'invoice'}.email",
        obj=doc,
        summary=f"{went} {what} to {to}",
        changes={"to": to, "cc": mail.cc, "status": mail.status},
    )
    return mail


def earlier_failure(company: Company, address: str) -> SentMail | None:
    """The last e-mail to an address, if it didn't arrive.

    Args:
        company: The sender.
        address: The address.

    Returns:
        The failed e-mail, or None when the last one went well.
    """
    last = SentMail.objects.filter(company=company, to__iexact=address).first()
    bounced = last is not None and last.status == Status.FAILED and last.to in last.problem
    return last if bounced else None


def problems(company: Company) -> list[SentMail]:
    """E-mails that didn't arrive and still need attention.

    A later e-mail about the same document, a paid invoice, an answered
    quote or a click on "I've handled this" ends the warning.

    Args:
        company: The sender.

    Returns:
        The e-mails, latest first.
    """
    seen: set[tuple[int | None, int | None]] = set()
    out = []
    recent = timezone.now() - dt.timedelta(days=90)
    for mail in SentMail.objects.filter(company=company, created_at__gte=recent).select_related(
        "invoice__contact", "quote__contact"
    ):
        about = (mail.invoice_id, mail.quote_id)
        if about in seen:
            continue
        seen.add(about)
        doc = mail.document
        waiting = doc.is_open if isinstance(doc, Quote) else doc.status == Invoice.Status.OPEN
        if waiting and mail.has_problem:
            out.append(mail)
    return out
