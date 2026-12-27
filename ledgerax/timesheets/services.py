"""Turn unbilled time into a draft invoice."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from django.db import transaction

from ledgerax.books.chart import revenue_account
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import recalculate
from ledgerax.sales.texts import text
from ledgerax.tenancy.models import Company
from ledgerax.timesheets.models import TimeEntry
from ledgerax.vatschemes.rates import sales_rate_for


class NothingToInvoiceError(ValueError):
    """There is no unbilled, billable time for the customer."""


def unbilled(company: Company, contact: Contact | None = None) -> Iterable[TimeEntry]:
    """Billable time entries that are not on any invoice yet.

    Args:
        company: The company.
        contact: Limit to one customer.

    Returns:
        A queryset ordered by date.
    """
    qs = TimeEntry.objects.filter(company=company, billable=True, invoice_line__isnull=True)
    if contact is not None:
        qs = qs.filter(contact=contact)
    return qs.select_related("contact", "user").order_by("date", "id")


def invoice_time(
    company: Company,
    contact: Contact,
    *,
    until: dt.date | None = None,
    entries: Iterable[TimeEntry] | None = None,
) -> Invoice:
    """Create a draft invoice with one line per unbilled time entry.

    Each entry is linked to its invoice line. Deleting the draft (or the line)
    releases the entries so they can be billed again.

    Args:
        company: The company sending the invoice.
        contact: The customer.
        until: Only bill time up to and including this date.
        entries: Specific entries to bill (must be unbilled and for ``contact``);
            defaults to all unbilled time for the customer.

    Returns:
        The draft invoice.

    Raises:
        NothingToInvoiceError: If there is no time to bill.
    """
    qs = unbilled(company, contact)
    if until is not None:
        qs = qs.filter(date__lte=until)  # type: ignore[attr-defined]
    if entries is not None:
        qs = qs.filter(pk__in=[e.pk for e in entries])  # type: ignore[attr-defined]
    todo = list(qs)
    if not todo:
        raise NothingToInvoiceError(f"There is no unbilled time for {contact}.")
    tax_rate = sales_rate_for(company, contact, dt.date.today())
    vat_code = tax_rate.treatment
    account = revenue_account(company, vat_code)
    with transaction.atomic():
        invoice = Invoice.objects.create(
            account_id=company.account_id,
            company=company,
            contact=contact,
            notes=text(contact.document_language, "hours_worked").format(
                start=f"{todo[0].date:%d-%m-%Y}", end=f"{todo[-1].date:%d-%m-%Y}"
            ),
        )
        for pos, entry in enumerate(todo, start=1):
            line = InvoiceLine.objects.create(
                invoice=invoice,
                position=pos,
                description=f"{entry.date:%d-%m-%Y} {entry.description}"[:300],
                quantity=entry.hours,
                unit_price=entry.hourly_rate,
                vat_code=vat_code,
                tax_rate=tax_rate,
                revenue_account=account,
            )
            entry.invoice_line = line
            entry.save(update_fields=["invoice_line"])
        recalculate(invoice)
    return invoice
