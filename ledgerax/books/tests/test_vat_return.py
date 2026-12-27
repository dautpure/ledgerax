"""VAT return: form figures, finalising and locking, late corrections, ICP, VAT unity."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.bank import services as bank
from ledgerax.bank.csv_import import ParsedLine
from ledgerax.bank.models import BankTransaction
from ledgerax.books.chart import ensure_chart
from ledgerax.books.models import VatPeriod, VatUnity, VatUnityMember
from ledgerax.books.posting import PostingError, period_for
from ledgerax.books.reports import balance
from ledgerax.books.vat_return import (
    build_return,
    finalise_period,
    finalise_unity,
    form_amount,
    mark_filed,
    reopen_period,
    unity_return,
)
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise
from ledgerax.vatschemes.icp import listings_for

D = Decimal
Q3 = dt.date(2026, 8, 10)


def _sale(company, contact, price, code="S21", date=Q3):
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=contact, issue_date=date
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=D(1), unit_price=D(price), vat_code=code
    )
    return finalise(inv)


def _row(ret, box):
    return next(r for r in ret.rows if r.box == box)


def test_form_rounding_is_in_your_favour():
    assert form_amount(D("100.99")) == D(100)
    assert form_amount(D("-100.99")) == D(-100)
    assert form_amount(D("10.01"), up=True) == D(11)


def test_return_figures_and_finalise_posts_settlement(books):
    company = books["company"]
    _sale(company, books["customer"], "1000.55")  # VAT 210.12
    _sale(company, books["eu_customer"], "500.00", "SEU")
    period = period_for(company, Q3)
    ret = build_return(period)
    assert _row(ret, "1a").turnover == D("1000.55") and _row(ret, "1a").vat == D("210.12")
    assert _row(ret, "1a").form_turnover == D(1000) and _row(ret, "1a").form_vat == D(210)
    assert _row(ret, "3b").form_turnover == D(500) and _row(ret, "3b").vat is None
    assert ret.payable == D("210.12") and ret.form_payable == D(210)

    period = finalise_period(period)
    assert period.status == VatPeriod.Status.LOCKED and period.payable == D(210)
    assert (period.figures or {})["payable"] == "210"
    # VAT accounts are cleared; 210 waits on the settlement account; 0.12 rounding gain.
    assert balance(company, "vat_high") == D(0)
    assert balance(company, "vat_settlement") == D(-210)
    assert balance(company, "rounding") == D("-0.12")
    with pytest.raises(PostingError, match="already"):
        finalise_period(period)


def test_late_invoice_goes_to_next_quarter_and_is_flagged(books):
    company = books["company"]
    _sale(company, books["customer"], "100.00")
    q3 = finalise_period(period_for(company, Q3))
    late = _sale(company, books["customer"], "200.00")  # dated in Q3, after the lock
    assert (late.vat_period.year, late.vat_period.quarter) == (2026, 4)
    ret = build_return(late.vat_period)
    assert late.journal_entry in ret.late_entries
    assert ret.late_vat == D("42.00") and not ret.needs_suppletie
    # The Q3 figures did not change.
    assert build_return(q3).payable == D(21)
    assert q3.payable == D(21)


def test_cannot_finalise_out_of_order_or_before_the_end(books):
    company = books["company"]
    _sale(company, books["customer"], "100.00", date=dt.date(2026, 5, 5))
    _sale(company, books["customer"], "100.00")
    with pytest.raises(PostingError, match="Q2 2026 first"):
        finalise_period(period_for(company, Q3))
    future = period_for(company, dt.date.today() + dt.timedelta(days=100))
    with pytest.raises(PostingError, match="runs until"):
        finalise_period(future)


def test_reopen_and_file(books):
    company = books["company"]
    _sale(company, books["customer"], "100.00")
    period = finalise_period(period_for(company, Q3))
    period = reopen_period(period)
    assert period.is_open and balance(company, "vat_high") == D(-21)
    assert balance(company, "vat_settlement") == D(0)
    period = finalise_period(period)
    # A linked payment blocks reopening.
    account = bank.default_bank_account(company)
    bank.import_lines(
        account,
        [ParsedLine(dt.date(2026, 10, 28), D("-21.00"), "Belastingdienst")],
        "x.csv",
    )
    tx = BankTransaction.objects.get(bank_account=account)
    assert bank.match_document(period) is not None
    assert bank.vat_open_amount(period) == D(0)
    assert balance(company, "vat_settlement") == D(0)
    with pytest.raises(PostingError, match="bank payment"):
        reopen_period(period)
    period = mark_filed(period, "AB-123")
    assert period.status == VatPeriod.Status.FILED and period.filing_reference == "AB-123"
    with pytest.raises(PostingError):
        reopen_period(period)
    assert tx.matches.count() == 1


def test_icp_listing(books):
    company = books["company"]
    _sale(company, books["eu_customer"], "500.00", "SEU")
    _sale(company, books["eu_customer"], "250.40", "SEU")
    _sale(company, books["customer"], "100.00")
    (listing,) = listings_for(company, [(2026, 3)])[(2026, 3)]
    (row,) = listing.lines
    assert (row.vat_number, row.country, row.services) == ("DE123456789", "DE", D("750.40"))
    assert row.form_services == D(750)


def test_vat_unity_combined_return(books):
    ops, hold = books["company"], books["acme_hold"]
    ensure_chart(hold)
    unity = VatUnity.objects.create(account=ops.account, name="Acme c.s.", representative=hold)
    for c in (ops, hold):
        VatUnityMember.objects.create(account=ops.account, unity=unity, company=c)
    hold_customer = Contact.objects.create(account=hold.account, company=hold, name="Klant")
    _sale(ops, books["customer"], "100.50")  # VAT 21.11
    _sale(hold, hold_customer, "100.50")  # VAT 21.11
    ur = unity_return(unity, 2026, 3)
    assert [c for c, _, _ in ur.members] == [hold, ops]
    assert ur.combined.payable == D("42.22") and ur.combined.form_payable == D(42)
    with pytest.raises(PostingError, match="VAT unity"):
        finalise_period(period_for(ops, Q3))
    ur = finalise_unity(unity, 2026, 3)
    assert not ur.is_open and ur.status_label == "Finalised"
    # Members settle in cents; the representative also books the rounding.
    assert balance(ops, "vat_settlement") == D("-21.11")
    assert balance(hold, "vat_settlement") == D("-20.89")
    assert balance(hold, "rounding") == D("-0.22")
