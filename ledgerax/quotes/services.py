"""Quote workflow: totals, sending, the client's decision, and turning it into an invoice."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.http import HttpRequest
from django.urls import reverse
from django.utils import timezone

from ledgerax.books.chart import ensure_chart
from ledgerax.books.posting import next_number
from ledgerax.books.tax import refresh_rates
from ledgerax.compliance.reminders import recipients
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.quotes.models import Quote, QuoteLine, default_valid_until, new_token
from ledgerax.sales.lines import copy_lines
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import recalculate as recalculate_invoice
from ledgerax.sales.services import vat_breakdown
from ledgerax.sales.texts import format_date, text

_LINK_KEY = re.compile(r"\A(\d{1,18})-([\w-]{43})\Z", re.ASCII)


class QuoteError(ValueError):
    """The quote's status doesn't allow the step; the message is shown to the user."""


def recalculate(quote: Quote) -> Quote:
    """Refresh a draft's totals from its lines and current tax rates, and save them.

    Args:
        quote: A draft quote.

    Returns:
        The same quote, updated.
    """
    refresh_rates(quote.lines.select_related("tax_rate", "quote"))
    rows = vat_breakdown(list(quote.lines.select_related("tax_rate")))
    quote.subtotal = sum((r.base for r in rows), ZERO)
    quote.vat_total = sum((r.vat for r in rows), ZERO)
    quote.total = quote.subtotal + quote.vat_total
    quote.save(update_fields=["subtotal", "vat_total", "total"])
    return quote


def _locked(quote: Quote) -> Quote:
    """Read a quote again and lock its row until the transaction ends.

    Args:
        quote: The quote.

    Returns:
        A fresh copy.
    """
    return Quote.objects.select_for_update().get(pk=quote.pk)


def public_url(quote: Quote, request: HttpRequest | None = None) -> str:
    """The web link to give to the client.

    Args:
        quote: The quote.
        request: The current request, to take the host from when
            ``LEDGERAX_SITE_URL`` is not set.

    Returns:
        An absolute URL (a path only when neither source knows the host).
    """
    path = reverse("quotes:public", args=[quote.link_key])
    if settings.LEDGERAX_SITE_URL:
        return f"{settings.LEDGERAX_SITE_URL}{path}"
    return request.build_absolute_uri(path) if request else path


def parse_link_key(key: str) -> tuple[int, str] | None:
    """Split a web link's key into account id and secret.

    Args:
        key: The last part of the link.

    Returns:
        ``(account id, token)``, or None when it can't be a real link.
    """
    match = _LINK_KEY.match(key)
    return (int(match[1]), match[2]) if match else None


def send(quote: Quote) -> Quote:
    """Number a draft and open its web link for the client.

    This doesn't mail the client. The user e-mails the link from Ledgerax
    (:mod:`ledgerax.outbox`) or sends it themselves.

    Args:
        quote: The draft.

    Returns:
        The sent quote.

    Raises:
        QuoteError: If it isn't a draft, has no lines or has already expired.
    """
    with transaction.atomic():
        quote = _locked(quote)
        if not quote.is_draft:
            raise QuoteError(f"{quote} was already sent.")
        if not quote.lines.exists():
            raise QuoteError("Add at least one line before sending.")
        if quote.valid_until < timezone.localdate():
            raise QuoteError("The quote's last day has passed. Pick a later date first.")
        recalculate(quote)
        if not quote.number:
            year = quote.issue_date.year
            quote.number = f"Q{year}-{next_number(quote.company, f'quote-{year}'):04d}"
        quote.status = Quote.Status.SENT
        quote.sent_at = timezone.now()
        quote.opened_at = None
        quote.save()
        audit.record("quote.send", obj=quote, summary=f"Sent {quote} (version {quote.version})")
    return quote


def revise(quote: Quote) -> Quote:
    """Take a sent or declined quote back to draft so it can be changed.

    It keeps its number and link. The client can't accept until it is sent
    again, and then only the new version.

    Args:
        quote: A sent, expired or declined quote.

    Returns:
        The quote as a draft with the next version number.

    Raises:
        QuoteError: If it is a draft already or was accepted.
    """
    with transaction.atomic():
        quote = _locked(quote)
        if quote.status not in {Quote.Status.SENT, Quote.Status.DECLINED}:
            raise QuoteError(
                "An accepted quote can't be changed. Copy it to make a new quote."
                if quote.status == Quote.Status.ACCEPTED
                else "This quote is already a draft."
            )
        was_declined = quote.status == Quote.Status.DECLINED
        audit.record(
            "quote.revise",
            obj=quote,
            summary=f"Changing {quote}, was {quote.display_status.lower()}",
            changes={"decision_note": quote.decision_note} if was_declined else {},
        )
        quote.status = Quote.Status.DRAFT
        quote.version += 1
        quote.decided_at = None
        quote.decided_by = quote.decision_note = ""
        quote.decided_online = False
        quote.decided_ip = None
        quote.save()
    return quote


def decide(
    quote: Quote,
    *,
    accept: bool,
    name: str,
    note: str = "",
    version: int | None = None,
    ip: str | None = None,
) -> Quote:
    """Record that the client accepted or declined.

    Args:
        quote: A sent quote.
        accept: True to accept, False to decline.
        name: Who decided.
        note: Remark or reason.
        version: The version the client saw, for a decision on the web page;
            None when the seller records a decision made by phone or e-mail.
        ip: The client's IP address, for a decision on the web page.

    Returns:
        The decided quote.

    Raises:
        QuoteError: If it isn't waiting for a decision, has expired (web page
            only) or changed since the client opened it.
    """
    online = version is not None
    with transaction.atomic():
        quote = _locked(quote)
        if quote.status != Quote.Status.SENT:
            raise QuoteError("This quote is not waiting for a decision.")
        if online and quote.version != version:
            raise QuoteError("This quote was changed after you opened it. Please read it again.")
        if online and accept and quote.is_expired:
            raise QuoteError("This quote has expired. Ask for a new one.")
        quote.status = Quote.Status.ACCEPTED if accept else Quote.Status.DECLINED
        quote.decided_at = timezone.now()
        quote.decided_by = name
        quote.decision_note = note
        quote.decided_online = online
        quote.decided_ip = ip if online else None
        quote.save()
        audit.record(
            "quote.accept" if accept else "quote.decline",
            obj=quote,
            summary=(
                f"{quote} (version {quote.version}, {quote.total}) "
                f"{quote.get_status_display().lower()} by {name}"
                f"{' on the web page' if online else ', recorded by hand'}"
            ),
            changes={"note": note},
        )
    return quote


def notify_seller(quote: Quote, link: str) -> int:
    """E-mail the company's owners that the client decided.

    Args:
        quote: The decided quote.
        link: Absolute URL of the quote in Ledgerax.

    Returns:
        The number of addresses mailed; none for demo companies.
    """
    if quote.company.account.is_demo:
        return 0
    to = [user.email for user in recipients(quote.company)]
    if not to:
        return 0
    verb = "accepted" if quote.status == Quote.Status.ACCEPTED else "declined"
    body = [
        f"{quote.decided_by} ({quote.contact.name}) {verb} quote {quote.number}, {quote.title}."
    ]
    if quote.decision_note:
        body += ["", f"Their note: {quote.decision_note}"]
    if quote.status == Quote.Status.ACCEPTED:
        body += ["", "Open the quote to turn it into an invoice:"]
    body += [link]
    for address in to:
        send_mail(
            f"Quote {quote.number} {verb} by {quote.contact.name}",
            "\n".join(body),
            settings.DEFAULT_FROM_EMAIL,
            [address],
        )
    return len(to)


def to_invoice(quote: Quote) -> Invoice:
    """Turn an accepted quote into a draft invoice with the same lines.

    The invoice date is today and the due date follows the customer's
    payment terms when the invoice is finalised.

    Args:
        quote: An accepted quote.

    Returns:
        The draft invoice.

    Raises:
        QuoteError: If the quote isn't accepted or was invoiced already.
    """
    with transaction.atomic():
        quote = _locked(quote)
        if quote.status != Quote.Status.ACCEPTED:
            raise QuoteError("Only an accepted quote can be invoiced.")
        if quote.invoice_id:
            raise QuoteError(f"{quote} is already on {quote.invoice}.")
        ensure_chart(quote.company)
        language = quote.contact.document_language
        invoice = Invoice.objects.create(
            account_id=quote.account_id,
            company=quote.company,
            contact=quote.contact,
            issue_date=timezone.localdate(),
            reference=quote.reference,
            language=language,
            notes=text(language, "as_agreed_in_quote").format(
                number=quote.number, date=format_date(quote.issue_date, language)
            ),
        )
        lines = quote.lines.select_related("tax_rate", "item", "revenue_account")
        copy_lines(lines, InvoiceLine, {"invoice": invoice})
        recalculate_invoice(invoice)
        quote.invoice = invoice
        quote.save(update_fields=["invoice"])
        audit.record("quote.invoice", obj=quote, summary=f"Made a draft invoice from {quote}")
    return invoice


def duplicate(quote: Quote) -> Quote:
    """Copy a quote to a new draft, e.g. to offer the same work again.

    Args:
        quote: Any quote.

    Returns:
        The new draft, dated today, with its own link.
    """
    with transaction.atomic():
        copy = Quote.objects.create(
            account_id=quote.account_id,
            company=quote.company,
            contact=quote.contact,
            title=quote.title,
            issue_date=timezone.localdate(),
            valid_until=default_valid_until(),
            reference=quote.reference,
            intro=quote.intro,
            terms=quote.terms,
            token=new_token(),
        )
        lines = quote.lines.select_related("tax_rate", "item", "revenue_account")
        copy_lines(lines, QuoteLine, {"quote": copy})
        recalculate(copy)
    return copy
