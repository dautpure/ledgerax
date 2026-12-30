"""Demo data for customer e-mail: a history on some documents. Nothing is really sent."""

from __future__ import annotations

import datetime as dt

from django.utils import timezone

from ledgerax.outbox.models import SentMail
from ledgerax.outbox.services import Draft, draft_invoice, draft_quote, reply_address
from ledgerax.quotes.models import Quote
from ledgerax.quotes.services import public_url
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

Status = SentMail.Status


def _record(draft: Draft, status: str, sent: dt.datetime, owner: User, problem: str = "") -> None:
    """Save one e-mail as if it had been sent.

    Args:
        draft: The e-mail.
        status: How it ended.
        sent: When.
        owner: Who sent it.
        problem: What went wrong.
    """
    doc = draft.document
    SentMail.objects.create(
        account_id=doc.account_id,
        company=doc.company,
        kind=draft.kind,
        invoice=doc if isinstance(doc, Invoice) else None,
        quote=doc if isinstance(doc, Quote) else None,
        to=doc.contact.email or "administratie@klant.example",
        reply_to=reply_address(doc.company, owner),
        subject=draft.subject,
        body=draft.body,
        attachment_name=draft.attachment_name,
        status=status,
        problem=problem,
        provider_id="demo",
        sent_by=owner,
        created_at=sent,
        delivered_at=sent + dt.timedelta(seconds=20) if status == Status.DELIVERED else None,
    )


def seed_sent_mails(company: Company, owner: User) -> int:
    """Give open invoices and quotes an e-mail; the newest invoice's one bounced.

    Args:
        company: A demo company with invoices and quotes.
        owner: The demo owner who sent them.

    Returns:
        The number of e-mails.
    """
    now = timezone.now()
    docs = Invoice.objects.filter(company=company, status=Invoice.Status.OPEN)
    rows = list(docs.select_related("contact", "company", "credited_invoice")[:6])
    for index, invoice in enumerate(rows):
        day = dt.datetime.combine(invoice.issue_date, dt.time(10, 15), now.tzinfo)
        draft = draft_invoice(invoice)
        to = invoice.contact.email or "administratie@klant.example"
        if index == 0:
            problem = (
                f"The e-mail to {to} was not delivered: the address doesn't exist. "
                "Check the address and send it again."
            )
            _record(draft, Status.FAILED, min(day, now), owner, problem)
        else:
            _record(draft, Status.DELIVERED, min(day, now), owner)
    quotes = [
        q
        for q in Quote.objects.filter(company=company, status=Quote.Status.SENT).select_related(
            "contact", "company"
        )
        if q.is_open
    ]
    for quote in quotes:
        _record(
            draft_quote(quote, public_url(quote)), Status.DELIVERED, quote.sent_at or now, owner
        )
    return len(rows) + len(quotes)
