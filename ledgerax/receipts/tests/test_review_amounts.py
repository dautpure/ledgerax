"""Receipt review: the total including VAT and the rate give the net amount and the VAT."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate
from ledgerax.purchases.models import Bill, Expense
from ledgerax.receipts import checks
from ledgerax.receipts.forms import lines_initial
from ledgerax.receipts.models import Receipt
from ledgerax.tenancy.models import Company

D = Decimal
TODAY = dt.date.today()


@pytest.fixture
def review(client, books):
    """Post the review form of a receipt nobody read, and return the receipt and the page."""
    company = books["company"]
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    default_tax_rate(company, "P21")
    account = LedgerAccount.objects.get(company=company, code="4500")
    receipt = Receipt.objects.create(
        company=company, file_name="r.pdf", status=Receipt.Status.TO_REVIEW
    )

    def post(total, *lines, action="save", kind="expense"):
        """Send ``(code, gross, vat)`` lines; return the receipt and the response."""
        data = {
            "supplier_name": "Kantoorshop",
            "receipt_date": TODAY.isoformat(),
            "total": total,
            "form-TOTAL_FORMS": len(lines),
            "form-INITIAL_FORMS": 0,
            "kind": kind,
            "paid_from": "bank",
            "action": action,
        }
        for i, (code, gross, vat) in enumerate(lines):
            data |= {
                f"form-{i}-tax_rate": default_tax_rate(company, code).pk,
                f"form-{i}-account": account.pk,
                f"form-{i}-gross": gross,
                f"form-{i}-vat": vat,
            }
        response = client.post(reverse("receipts:review", args=[receipt.pk]), data)
        receipt.refresh_from_db()
        return receipt, response

    return post


def amounts(receipt):
    """Net and VAT of each stored line."""
    return [(ln["net"], ln["vat"]) for ln in receipt.lines]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("P21", ("100.00", "21.00")),
        ("P9", ("111.01", "9.99")),
        ("P0", ("121.00", "0.00")),
        ("PRC", ("121.00", "0.00")),
        ("PEU", ("121.00", "0.00")),
    ],
)
def test_total_and_rate_are_enough(review, code, expected):
    receipt, _ = review("121", (code, "", ""))
    assert amounts(receipt) == [expected]
    assert {c.level for c in checks.run(receipt)} == {"ok"}


def test_last_empty_line_is_the_rest_of_the_total(review):
    receipt, _ = review("48.40", ("P21", "36.41", ""), ("P9", "", ""))
    assert amounts(receipt) == [("30.09", "6.32"), ("11.00", "0.99")]
    # Opened again it still follows the total.
    assert [ln["gross"] for ln in lines_initial(receipt)] == [D("36.41"), None]


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        ([("P21", "", ""), ("P9", "", "")], b"Enter the amount including VAT."),
        ([("P21", "48.40", ""), ("P9", "", "")], b"Nothing of the total is left"),
        ([("P0", "", "2.00")], b"has no VAT on the receipt"),
        ([("P21", "", "60.00")], b"must be part of the amount"),
    ],
)
def test_impossible_amounts_are_refused(review, lines, message):
    receipt, response = review("48.40", *lines)
    assert message in response.content
    assert receipt.lines == []


@pytest.mark.parametrize("kind", ["expense", "bill"])
def test_printed_vat_is_what_gets_booked(review, kind):
    receipt, _ = review("121", ("P21", "", "20.98"), action="book", kind=kind)
    assert receipt.status == Receipt.Status.BOOKED
    if kind == "expense":
        expense = Expense.objects.get(receipt=receipt)
        assert (expense.net_amount, expense.vat_amount) == (D("100.02"), D("20.98"))
    else:
        bill = Bill.objects.get(pk=receipt.bill_id)
        assert (bill.subtotal, bill.vat_total, bill.total) == (D("100.02"), D("20.98"), D(121))


def test_bill_total_is_the_total_on_the_receipt(review):
    """10.00 at 21% is 8.26 + 1.74, although 21% of 8.26 is 1.73."""
    receipt, _ = review("10.00", ("P21", "", ""), action="book", kind="bill")
    assert Bill.objects.get(pk=receipt.bill_id).total == D("10.00")


@pytest.mark.parametrize("kind", ["expense", "bill"])
def test_reverse_charge_declares_vat_on_top_of_the_total(review, kind):
    receipt, _ = review("100", ("PEU", "", ""), action="book", kind=kind)
    if kind == "expense":
        expense = Expense.objects.get(receipt=receipt)
        assert (expense.gross_amount, expense.vat_amount) == (D(100), D(21))
        entry = expense.journal_entry
    else:
        bill = Bill.objects.get(pk=receipt.bill_id)
        assert bill.total == D(100)
        entry = bill.journal_entry
    assert entry is not None
    vat = entry.lines.filter(ledger_account__system_key__in=["vat_input", "vat_reverse"])
    assert sorted((ln.debit, ln.credit) for ln in vat) == [(D(0), D(21)), (D(21), D(0))]


def test_vat_is_a_cost_without_vat_rights(review, books):
    Company.objects.filter(pk=books["company"].pk).update(vat_status=Company.VatStatus.NONE)
    receipt, _ = review("121", ("P21", "", ""), action="book")
    entry = Expense.objects.get(receipt=receipt).journal_entry
    assert entry is not None
    assert sum((ln.debit for ln in entry.lines.filter(ledger_account__code="4500")), D(0)) == D(121)


def test_read_amounts_are_kept(books):
    """Read VAT that differs from the calculation stays, and so does a line that is off."""
    company = books["company"]
    rate = default_tax_rate(company, "P21").pk
    line = {"net": "100.02", "vat": "20.98", "tax_rate": rate, "account": None}
    receipt = Receipt(company=company, total=D(121), lines=[line])
    assert (lines_initial(receipt)[0]["gross"], lines_initial(receipt)[0]["vat"]) == (
        None,
        D("20.98"),
    )
    receipt.total = D(150)
    assert lines_initial(receipt)[0]["gross"] == D(121)
