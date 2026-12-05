"""Timesheets feed invoices, and the link to the VAT period is kept."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.core.rls import tenant_context
from ledgerax.sales.services import finalise
from ledgerax.timesheets.models import TimeEntry
from ledgerax.timesheets.services import NothingToInvoiceError, invoice_time, unbilled

D = Decimal


def _time(books, day, hours="8", billable=True, contact=None):
    company = books["company"]
    contact = contact or books["customer"]
    return TimeEntry.objects.create(
        account=company.account,
        company=company,
        user=books["alice"],
        contact=contact,
        date=dt.date(2026, 11, day),
        hours=D(hours),
        description=f"Work day {day}",
        hourly_rate=contact.default_rate,
        billable=billable,
    )


def test_invoice_time_links_entries_to_invoice_and_vat_period(books):
    e1, e2 = _time(books, 2), _time(books, 3, "4.5")
    _time(books, 4, billable=False)
    _time(books, 5, contact=books["eu_customer"])
    invoice = invoice_time(books["company"], books["customer"])
    assert invoice.lines.count() == 2
    assert invoice.subtotal == D("1187.50")
    e1.refresh_from_db()
    assert e1.invoice_line.invoice == invoice and e1.is_billed and not e1.is_locked
    finalise(invoice)
    e2.refresh_from_db()
    assert e2.is_locked
    assert str(e2.invoice_line.invoice.vat_period) == "Q4 2026"
    assert list(unbilled(books["company"], books["customer"])) == []
    with pytest.raises(NothingToInvoiceError):
        invoice_time(books["company"], books["customer"])


def test_deleting_draft_releases_time(books):
    entry = _time(books, 2)
    invoice = invoice_time(books["company"], books["customer"], until=dt.date(2026, 11, 30))
    invoice.delete()
    entry.refresh_from_db()
    assert not entry.is_billed


def test_amount(books):
    assert _time(books, 2, "1.25").amount == D("118.75")


def test_time_is_isolated(books):
    _time(books, 2)
    with tenant_context(books["beta"].pk):
        assert not TimeEntry.objects.exists()
