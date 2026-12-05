"""Invoices and credit notes: totals, numbering, posting, payments, reverse charge."""

import datetime as dt
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from ledgerax.books.models import VatPeriod
from ledgerax.books.posting import PostingError
from ledgerax.books.reports import balance, vat_summary
from ledgerax.core.rls import tenant_context
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import (
    create_credit_note,
    finalise,
    receivables_summary,
    record_payment,
    vat_breakdown,
)

D = Decimal


def _invoice(
    books, contact=None, lines=(("Consulting", "10", "95.00", "S21"),), date=dt.date(2026, 11, 2)
):
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=contact or books["customer"],
        issue_date=date,
    )
    for i, (desc, qty, price, code) in enumerate(lines):
        InvoiceLine.objects.create(
            invoice=inv,
            position=i,
            description=desc,
            quantity=D(qty),
            unit_price=D(price),
            vat_code=code,
        )
    return inv


def test_vat_is_computed_per_code_on_the_total(books):
    inv = _invoice(
        books, lines=[("a", "1", "0.05", "S21"), ("b", "1", "0.05", "S21"), ("c", "3", "10", "S9")]
    )
    rows = {r.code: r for r in vat_breakdown(list(inv.lines.all()))}
    assert rows["S21"].base == D("0.10") and rows["S21"].vat == D("0.02")
    assert rows["S9"].vat == D("2.70")


def test_finalise_numbers_posts_and_links_vat_period(books):
    inv = finalise(_invoice(books))
    assert inv.number == "2026-0001"
    assert inv.status == Invoice.Status.OPEN
    assert (inv.subtotal, inv.vat_total, inv.total) == (D("950.00"), D("199.50"), D("1149.50"))
    assert inv.due_date == dt.date(2026, 11, 16)
    assert str(inv.vat_period) == "Q4 2026"
    company = books["company"]
    assert balance(company, "receivables") == D("1149.50")
    assert balance(company, "vat_high") == D("-199.50")
    assert finalise(_invoice(books)).number == "2026-0002"
    with pytest.raises(PostingError, match="already final"):
        finalise(inv)


def test_finalise_needs_lines(books):
    with pytest.raises(PostingError, match="at least one line"):
        finalise(_invoice(books, lines=[]))


def test_reverse_charge_needs_vat_number(books):
    contact = books["eu_customer"]
    contact.vat_number = ""
    contact.save()
    with pytest.raises(PostingError, match="VAT number"):
        finalise(_invoice(books, contact=contact, lines=[("x", "1", "100", "SEU")]))


def test_eu_invoice_has_no_vat_and_lands_in_box_3b(books):
    inv = finalise(_invoice(books, contact=books["eu_customer"], lines=[("x", "2", "500", "SEU")]))
    assert (inv.vat_total, inv.total) == (D(0), D("1000.00"))
    rows = vat_breakdown(list(inv.lines.all()))
    assert "reverse-charged" in rows[0].note
    boxes, payable = vat_summary(inv.vat_period)  # type: ignore[arg-type]
    assert [(b.box, b.turnover) for b in boxes] == [("3b", D("1000.00"))]
    assert payable == D(0)


def test_payment_clears_receivable(books):
    inv = finalise(_invoice(books))
    record_payment(inv, dt.date(2026, 11, 10))
    company = books["company"]
    assert inv.status == Invoice.Status.PAID
    assert balance(company, "receivables") == D(0)
    assert balance(company, "bank") == D("1149.50")
    with pytest.raises(PostingError):
        record_payment(inv, dt.date(2026, 11, 10))


def test_full_credit_note_cancels_invoice(books):
    inv = finalise(_invoice(books))
    note = create_credit_note(inv)
    assert note.is_draft and note.total == inv.total
    note = finalise(note)
    inv.refresh_from_db()
    assert note.number.startswith("CN")
    assert inv.status == Invoice.Status.CREDITED
    assert note.signed_total == -inv.total
    assert balance(books["company"], "receivables") == D(0)
    _, payable = vat_summary(inv.vat_period)  # type: ignore[arg-type]
    assert payable == D(0)


def test_credit_note_of_paid_invoice_is_refunded(books):
    inv = finalise(_invoice(books))
    record_payment(inv, dt.date(2026, 11, 10))
    note = finalise(create_credit_note(inv))
    assert note.status == Invoice.Status.OPEN
    assert receivables_summary(books["company"])["open"] == -inv.total
    record_payment(note, dt.date(2026, 11, 12))
    assert balance(books["company"], "bank") == D(0)


def test_cannot_credit_a_draft(books):
    with pytest.raises(PostingError):
        create_credit_note(_invoice(books))


def test_invoice_dated_in_a_filed_quarter_is_reported_in_the_next_one(books):
    VatPeriod.objects.create(
        account=books["acme"],
        company=books["company"],
        year=2026,
        quarter=4,
        status=VatPeriod.Status.FILED,
    )
    inv = finalise(_invoice(books))
    assert inv.issue_date == dt.date(2026, 11, 2)
    assert inv.vat_period is not None
    assert (inv.vat_period.year, inv.vat_period.quarter) == (2027, 1)


def test_overdue_and_summary(books):
    inv = finalise(_invoice(books, date=dt.date(2026, 1, 5)))
    assert inv.is_overdue and inv.display_status == "Overdue"
    summary = receivables_summary(books["company"])
    assert summary == {"open": inv.total, "overdue": inv.total}


def test_number_is_required_once_final(books):
    inv = _invoice(books)
    with pytest.raises(DatabaseError), transaction.atomic():
        Invoice.objects.filter(pk=inv.pk).update(status="open")


def test_invoices_are_isolated(books):
    finalise(_invoice(books))
    with tenant_context(books["beta"].pk):
        assert not Invoice.objects.exists()
        assert not InvoiceLine.objects.exists()
