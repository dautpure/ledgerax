"""Products and services: validation, suggested items, line prefill, screens and isolation."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.tax import default_tax_rate
from ledgerax.catalog.models import Item
from ledgerax.catalog.services import (
    SUGGESTED_ITEMS,
    add_suggested_items,
    purchase_picker_data,
    sales_picker_data,
)
from ledgerax.core.rls import tenant_context
from ledgerax.purchases.models import Bill
from ledgerax.sales.models import Invoice, InvoiceLine

D = Decimal


@pytest.fixture
def owner(client, books):
    """Alice signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def _item(books, **kw):
    company = books["company"]
    data = {
        "company": company,
        "name": "Advice",
        "sales_price": D("120.00"),
        "sales_tax_rate": default_tax_rate(company, "S9"),
        **kw,
    }
    item = Item(**data)
    item.save()
    return item


def test_item_needs_rates_for_the_sides_it_is_used_on(books):
    company = books["company"]
    with pytest.raises(ValidationError) as err:
        Item(company=company, name="x", is_sold=True, is_purchased=True).clean()
    assert {"sales_tax_rate", "purchase_tax_rate", "expense_account"} <= set(err.value.message_dict)
    with pytest.raises(ValidationError, match="sales rate"):
        Item(company=company, name="x", sales_tax_rate=default_tax_rate(company, "P21")).clean()
    with pytest.raises(ValidationError, match="sell, buy or both"):
        Item(company=company, name="x", is_sold=False).clean()


def test_suggested_items_use_the_company_rates_once(books):
    company = books["company"]
    assert add_suggested_items(company) == len(SUGGESTED_ITEMS)
    assert add_suggested_items(company) == 0
    books_item = Item.objects.get(company=company, name="Books and e-books")
    assert books_item.sales_tax_rate == default_tax_rate(company, "S9")
    lunch = Item.objects.get(company=company, name="Business lunch")
    assert lunch.purchase_tax_rate is not None and lunch.expense_account is not None
    assert lunch.purchase_tax_rate.treatment == "P9" and lunch.expense_account.code == "4410"
    assert str(books_item.pk) in sales_picker_data(company)
    assert str(lunch.pk) in purchase_picker_data(company)
    assert str(lunch.pk) not in sales_picker_data(company)


def test_invoice_line_is_filled_from_the_item(owner, books):
    item = _item(books, description="Advice session")
    rate = item.sales_tax_rate
    data = {
        "contact": books["customer"].pk,
        "issue_date": "2026-11-10",
        "due_date": "",
        "reference": "",
        "notes": "",
        "lines-TOTAL_FORMS": "1",
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
        "lines-0-item": item.pk,
        "lines-0-description": "",
        "lines-0-quantity": "2",
        "lines-0-unit_price": "",
        "lines-0-tax_rate": rate.pk,
        "lines-0-revenue_account": "",
    }
    r = owner.post(reverse("sales:create"), data)
    assert r.status_code == 302
    line = InvoiceLine.objects.get()
    assert (line.description, line.unit_price, line.item) == ("Advice session", D("120.00"), item)
    assert line.vat_code == "S9" and line.vat_rate == D("9.00")
    assert Invoice.objects.get().total == D("261.60")


def test_line_values_override_the_item(owner, books):
    item = _item(books)
    s21 = default_tax_rate(books["company"], "S21")
    data = {
        "contact": books["customer"].pk,
        "issue_date": "2026-11-10",
        "due_date": "",
        "reference": "",
        "notes": "",
        "lines-TOTAL_FORMS": "1",
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
        "lines-0-item": item.pk,
        "lines-0-description": "Special advice",
        "lines-0-quantity": "1",
        "lines-0-unit_price": "100.00",
        "lines-0-tax_rate": s21.pk,
        "lines-0-revenue_account": "",
    }
    assert owner.post(reverse("sales:create"), data).status_code == 302
    line = InvoiceLine.objects.get()
    assert (line.description, line.unit_price, line.tax_rate) == (
        "Special advice",
        D("100.00"),
        s21,
    )


def test_bill_line_is_filled_from_the_item(owner, books):
    company = books["company"]
    add_suggested_items(company)
    lunch = Item.objects.get(company=company, name="Business lunch")
    data = {
        "contact": books["supplier"].pk,
        "supplier_reference": "R-1",
        "bill_date": "2026-11-05",
        "due_date": "",
        "notes": "",
        "lines-TOTAL_FORMS": "1",
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
        "lines-0-item": lunch.pk,
        "lines-0-description": "",
        "lines-0-expense_account": "",
        "lines-0-tax_rate": lunch.purchase_tax_rate_id,
        "lines-0-net_amount": "50.00",
    }
    assert owner.post(reverse("purchases:bill_create"), data).status_code == 302
    line = Bill.objects.get().lines.get()
    assert line.expense_account.code == "4410" and line.vat_amount == D("4.50")


def test_tax_rate_and_item_screens(owner, books):
    company = books["company"]
    for url in (
        reverse("books:tax_rates"),
        reverse("books:tax_rate_create") + "?treatment=SOT",
        reverse("catalog:items"),
        reverse("catalog:items") + "?show=bought&q=x",
        reverse("catalog:create"),
    ):
        assert owner.get(url).status_code == 200, url
    r = owner.post(
        reverse("books:tax_rate_create"),
        {
            "name": "5.5% books (FR)",
            "treatment": "SOT",
            "rate": "5.5",
            "invoice_note": "",
            "is_active": "on",
        },
    )
    custom = TaxRate.objects.get(company=company, name="5.5% books (FR)")
    assert r.status_code == 302 and custom.is_active and not custom.is_system
    r = owner.post(
        reverse("books:tax_rate_create"),
        {"name": "Wrong", "treatment": "SEU", "rate": "21", "invoice_note": ""},
    )
    assert r.status_code == 200 and b"use 0%" in r.content
    s9 = default_tax_rate(company, "S9")
    owner.post(
        reverse("books:tax_rate_edit", args=[s9.pk]),
        {"name": s9.name, "treatment": "S21", "rate": "9.5", "invoice_note": "", "is_active": "on"},
    )
    s9.refresh_from_db()
    assert s9.rate == D("9.50") and s9.treatment == "S9"  # treatment of a standard rate is fixed
    assert owner.get(reverse("books:tax_rate_edit", args=[s9.pk])).status_code == 200
    r = owner.post(
        reverse("catalog:create"),
        {
            "name": "Workshop",
            "kind": "service",
            "unit": "day",
            "is_sold": "on",
            "sales_price": "950",
            "sales_tax_rate": custom.pk,
            "purchase_tax_rate": default_tax_rate(company, "P21").pk,
            "is_active": "on",
        },
    )
    item = Item.objects.get(name="Workshop")
    assert r.status_code == 302 and item.sales_tax_rate == custom
    assert item.purchase_tax_rate is None  # not bought, so no purchase default saved
    assert owner.get(reverse("catalog:edit", args=[item.pk])).status_code == 200
    owner.post(reverse("catalog:suggest"))
    assert Item.objects.filter(company=company).count() == len(SUGGESTED_ITEMS) + 1


def test_used_items_and_rates_are_switched_off_not_deleted(owner, books):
    company = books["company"]
    custom = TaxRate(company=company, name="13%", treatment="SOT", rate=D(13))
    custom.save()
    item = _item(books, sales_tax_rate=custom)
    unused = _item(books, name="Unused")
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 11, 2),
    )
    InvoiceLine.objects.create(
        invoice=inv, description="x", unit_price=D(1), item=item, tax_rate=custom
    )
    owner.post(reverse("catalog:delete", args=[item.pk]))
    owner.post(reverse("catalog:delete", args=[unused.pk]))
    owner.post(reverse("books:tax_rate_delete", args=[custom.pk]))
    item.refresh_from_db()
    custom.refresh_from_db()
    assert not item.is_active and not custom.is_active
    assert not Item.objects.filter(pk=unused.pk).exists()
    s21 = default_tax_rate(company, "S21")
    owner.post(reverse("books:tax_rate_delete", args=[s21.pk]))
    assert TaxRate.objects.filter(pk=s21.pk).exists()


def test_read_only_members_cannot_change_rates_or_items(client, books):
    from ledgerax.tenancy.models import Membership

    Membership.objects.filter(user=books["bob"], company=books["company"]).update(role="read_only")
    client.force_login(books["bob"])
    assert client.get(reverse("catalog:items")).status_code == 200
    assert client.post(reverse("catalog:suggest")).status_code == 403
    assert client.post(reverse("books:tax_rate_create"), {}).status_code == 403
    assert not Item.objects.exists()


def test_other_company_items_are_not_reachable(owner, books):
    other = books["acme_hold"]
    foreign = Item(company=other, name="Holding fee", sales_tax_rate=default_tax_rate(other, "S21"))
    foreign.save()
    assert owner.get(reverse("catalog:edit", args=[foreign.pk])).status_code == 404
    rate = default_tax_rate(other, "S9")
    assert owner.get(reverse("books:tax_rate_edit", args=[rate.pk])).status_code == 404


def test_items_are_isolated(books):
    _item(books)
    with tenant_context(books["beta"].pk):
        assert not Item.objects.exists()
        assert not LedgerAccount.objects.exists()
