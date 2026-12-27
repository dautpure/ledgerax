"""The search box in the top bar: what it finds, and what it must not show."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.bank.csv_import import ParsedLine
from ledgerax.bank.services import default_bank_account, import_lines
from ledgerax.books.models import LedgerAccount
from ledgerax.purchases.models import Bill, Expense
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise

D = Decimal
URL = reverse("web:search")


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


@pytest.fixture
def records(books):
    """An invoice of 1.149,50, its bank line, a bill and an expense."""
    company = books["company"]
    own = {"account": company.account, "company": company}
    inv = Invoice.objects.create(
        **own, contact=books["customer"], issue_date=dt.date(2026, 11, 2), reference="PO-77"
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=D(1), unit_price=D("950.00")
    )
    inv = finalise(inv)
    Bill.objects.create(
        **own,
        contact=books["supplier"],
        supplier_reference="LEV-9",
        bill_date=dt.date(2026, 11, 4),
        total=D("1149.50"),
    )
    Expense.objects.create(
        **own,
        merchant="Albert Heijn",
        description="Lunch",
        date=dt.date(2026, 11, 5),
        expense_account=LedgerAccount.objects.get(company=company, code="4200"),
        gross_amount=D("23.40"),
    )
    line = ParsedLine(dt.date(2026, 11, 20), D("1149.50"), "Klant B.V.", "", f"Fact {inv.number}")
    import_lines(default_bank_account(company), [line], "a.csv")
    return inv


def _found(client, q):
    """Group titles and their counts for a query."""
    r = client.get(URL, {"q": q})
    assert r.status_code == 200
    return {g.title: g.count for g in r.context["groups"]}


def test_finds_by_name_number_reference_and_amount(owner, records):
    sales = "Invoices and credit notes"
    assert _found(owner, "klant") == {"Bank lines": 1, sales: 1}
    assert _found(owner, records.number) == {"Bank lines": 1, sales: 1}
    assert _found(owner, "po-77") == {sales: 1}
    assert _found(owner, "lev-9") == {"Bills": 1}
    assert _found(owner, "albert") == {"Expenses": 1}
    assert _found(owner, "1.149,50") == {"Bank lines": 1, sales: 1, "Bills": 1}
    assert _found(owner, "") == {} and _found(owner, "zzzz") == {}
    assert "Nothing found" in owner.get(URL, {"q": "zzzz"}).content.decode()


def test_help_pages_are_found_too_and_text_is_escaped(owner):
    page = owner.get(URL, {"q": "credit note"}).content.decode()
    assert "Help and academy" in page
    assert "<script>x" not in owner.get(URL, {"q": "<script>x"}).content.decode()


def test_only_the_active_company_is_searched(client, books, records):
    other = books["beta_co"]
    line = ParsedLine(dt.date(2026, 11, 20), D("5.00"), "Klant geheim")
    import_lines(default_bank_account(other), [line], "b.csv")
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    assert "geheim" not in client.get(URL, {"q": "klant"}).content.decode()


def test_sales_is_left_out_when_the_company_has_no_sales(owner, books, records):
    books["company"].sells_to_customers = False
    books["company"].save()
    assert "Invoices and credit notes" not in _found(owner, "klant")


def test_top_bar_searches_records_with_a_company_and_help_without(client, owner, books):
    assert f'action="{URL}"' in owner.get("/").content.decode()
    assert client.get(URL).status_code == 200


def test_long_lists_show_ten_and_the_count(owner, books):
    lines = [ParsedLine(dt.date(2026, 11, 1), D(n), "Veel", "", str(n)) for n in range(1, 15)]
    import_lines(default_bank_account(books["company"]), lines, "c.csv")
    r = owner.get(URL, {"q": "veel"})
    (group,) = [g for g in r.context["groups"] if g.title == "Bank lines"]
    assert group.count == 14 and len(group.hits) == 10
    assert "Show all" in r.content.decode()
