"""Bills and expenses post costs and input VAT correctly."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.books.models import LedgerAccount
from ledgerax.books.posting import PostingError
from ledgerax.books.reports import balance, vat_summary
from ledgerax.core.rls import tenant_context
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.purchases.services import (
    approve_bill,
    pay_bill,
    payables_summary,
    post_expense,
    void_expense,
)

D = Decimal


def _account(books, code):
    return LedgerAccount.objects.get(company=books["company"], code=code)


def _bill(books, supplier=None, code="P21", net="100.00", ref="F-1"):
    company = books["company"]
    bill = Bill.objects.create(
        account=company.account,
        company=company,
        contact=supplier or books["supplier"],
        supplier_reference=ref,
        bill_date=dt.date(2026, 11, 4),
    )
    BillLine.objects.create(
        bill=bill,
        description="Laptop stand",
        expense_account=_account(books, "4300"),
        vat_code=code,
        net_amount=D(net),
    )
    return bill


def test_bill_approval_and_payment(books):
    bill = approve_bill(_bill(books))
    company = books["company"]
    assert (bill.subtotal, bill.vat_total, bill.total) == (D(100), D(21), D(121))
    assert bill.status == Bill.Status.OPEN and bill.due_date == dt.date(2026, 12, 4)
    assert balance(company, "payables") == D(-121)
    assert balance(company, "vat_input") == D(21)
    assert payables_summary(company)["open"] == D(121)
    pay_bill(bill, dt.date(2026, 11, 20))
    assert balance(company, "payables") == D(0)
    with pytest.raises(PostingError):
        pay_bill(bill, dt.date(2026, 11, 20))
    with pytest.raises(PostingError):
        approve_bill(bill)


def test_eu_reverse_charge_bill(books):
    bill = approve_bill(_bill(books, books["eu_supplier"], "PEU", "200.00"))
    assert (bill.vat_total, bill.total) == (D(0), D(200))
    boxes, payable = vat_summary(bill.vat_period)  # type: ignore[arg-type]
    by_box = {b.box: b for b in boxes}
    assert by_box["4b"].vat == D(42) and by_box["5b"].vat == D(42)
    assert payable == D(0)


def test_bill_needs_lines(books):
    bill = _bill(books)
    bill.lines.all().delete()
    with pytest.raises(PostingError, match="at least one line"):
        approve_bill(bill)


def test_expense_paid_privately_goes_to_director_account(books):
    company = books["company"]
    exp = post_expense(
        Expense(
            company=company,
            date=dt.date(2026, 11, 6),
            merchant="Albert Heijn",
            description="Lunch with client",
            expense_account=_account(books, "4410"),
            vat_code="P9",
            gross_amount=D("21.80"),
            paid_from=Expense.PaidFrom.PRIVATE,
        )
    )
    assert exp.vat_amount == D("1.80") and exp.net_amount == D("20.00")
    assert balance(company, "dga_current") == D("-21.80")
    void_expense(exp)
    assert exp.is_void
    assert balance(company, "dga_current") == D(0)
    with pytest.raises(PostingError):
        void_expense(exp)
    with pytest.raises(PostingError):
        post_expense(exp)


def test_expenses_are_isolated(books):
    _bill(books)
    with tenant_context(books["beta"].pk):
        assert not Bill.objects.exists() and not BillLine.objects.exists()
        assert not Expense.objects.exists()
