"""Demo quotes in every status, and recurring invoices with one invoice made.

Called by :func:`ledgerax.demo.services.seed_demo` after the books of a
company exist, so its customers and tax rates can be used.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.utils import timezone

from ledgerax.books.tax import default_tax_rate
from ledgerax.crm.models import Contact
from ledgerax.quotes.models import Quote, QuoteLine
from ledgerax.quotes.services import decide, recalculate, send, to_invoice
from ledgerax.recurring.models import RecurringInvoice, RecurringLine
from ledgerax.recurring.services import run_one
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal

#: (subject, days ago, days valid, end state, lines of (description, quantity, price)).
QUOTES = (
    ("CRM migration", 40, 30, "invoiced", (("Migration plan", 1, "1500"), ("Migration", 5, "880"))),
    ("Monthly support contract", 12, 30, "accepted", (("Support {n} hours per month", 1, "960"),)),
    ("Customer portal", 6, 30, "sent", (("Design", 24, "95"), ("Development", 80, "110"))),
    ("Security review", 50, 30, "sent", (("Review and report", 1, "2750"),)),
    ("Office move IT support", 20, 30, "declined", (("On-site support", 16, "95"),)),
    ("Data warehouse", 0, 30, "draft", (("Discovery workshop", 2, "1100"),)),
)


def _quote(company: Company, contact: Contact, template: tuple, today: dt.date) -> Quote:
    """Make one demo quote and take it to its end state.

    Args:
        company: The demo company.
        contact: The customer.
        template: A row of :data:`QUOTES`.
        today: Reference date.

    Returns:
        The quote.
    """
    title, days_ago, days_valid, state, lines = template
    issued = today - dt.timedelta(days=days_ago)
    quote = Quote.objects.create(
        account_id=company.account_id,
        company=company,
        contact=contact,
        title=title,
        issue_date=issued,
        # Sent quotes must be open when sent; the real last day is set below.
        valid_until=max(today, issued + dt.timedelta(days=days_valid)),
        intro="Thank you for your time. We are happy to offer you the following.",
        terms="Half on approval, half on delivery. Travel within the Netherlands is included.",
    )
    rate = default_tax_rate(company, contact.sales_vat_code)
    for position, (description, quantity, price) in enumerate(lines, start=1):
        QuoteLine.objects.create(
            quote=quote,
            position=position,
            description=description.replace("{n}", "8"),
            quantity=D(quantity),
            unit_price=D(price),
            tax_rate=rate,
        )
    recalculate(quote)
    if state == "draft":
        return quote
    quote = send(quote)
    if state in {"accepted", "invoiced", "declined"}:
        quote = decide(
            quote,
            accept=state != "declined",
            name="Sanne de Vries",
            note="We chose another supplier." if state == "declined" else "",
            version=quote.version,
        )
    if state == "invoiced":
        to_invoice(quote)
    stamp = timezone.now() - dt.timedelta(days=days_ago)
    Quote.objects.filter(pk=quote.pk).update(
        valid_until=issued + dt.timedelta(days=days_valid),
        sent_at=stamp,
        decided_at=min(stamp + dt.timedelta(days=3), timezone.now()) if quote.decided_at else None,
    )
    return quote


def seed_company_quotes(company: Company, owner: User, today: dt.date | None = None) -> int:
    """Give a demo company quotes and recurring invoices.

    Args:
        company: A demo company with books.
        owner: The demo user who posts documents.
        today: Reference date (defaults to today).

    Returns:
        The number of quotes and recurring invoices.
    """
    today = today or timezone.localdate()
    customers = list(
        Contact.objects.filter(company=company, is_customer=True, is_active=True).order_by("pk")
    )
    if not customers:
        return 0
    for i, template in enumerate(QUOTES):
        _quote(company, customers[i % len(customers)], template, today)
    schedules = (
        ("Hosting and maintenance", 1, "Hosting and maintenance {period}", "185", "active"),
        ("Yearly licence", 12, "Software licence {period}", "1200", "active"),
        ("Interim advice", 3, "Advice retainer {period}", "2400", "paused"),
    )
    for i, (name, months, text, price, status) in enumerate(schedules):
        contact = customers[i % len(customers)]
        schedule = RecurringInvoice.objects.create(
            account_id=company.account_id,
            company=company,
            contact=contact,
            name=name,
            every_months=months,
            # The monthly one is due today, so the demo has an invoice it made.
            next_date=today if months == 1 else today + dt.timedelta(days=30 * i),
            status=status,
        )
        RecurringLine.objects.create(
            recurring=schedule,
            position=1,
            description=text,
            unit_price=D(price),
            tax_rate=default_tax_rate(company, contact.sales_vat_code),
        )
        run_one(schedule, today, owner)
    return len(QUOTES) + len(schedules)
