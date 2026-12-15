"""Every module screen renders, writes go through the forms, and roles are enforced."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.tax import default_tax_rate
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise
from ledgerax.timesheets.models import TimeEntry
from ledgerax.web.navigation import NAVIGATION

D = Decimal


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


@pytest.fixture
def sample(books):
    """One final invoice, one draft bill, one expense and one time entry."""
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 11, 2),
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Consulting", quantity=D(2), unit_price=D(100)
    )
    inv = finalise(inv)
    bill = Bill.objects.create(
        account=company.account,
        company=company,
        contact=books["supplier"],
        supplier_reference="F-9",
        bill_date=dt.date(2026, 11, 3),
    )
    BillLine.objects.create(
        bill=bill,
        description="Paper",
        expense_account=LedgerAccount.objects.get(company=company, code="4300"),
        net_amount=D(10),
    )
    from ledgerax.purchases.services import post_expense

    exp = post_expense(
        Expense(
            company=company,
            date=dt.date(2026, 11, 4),
            merchant="NS",
            description="Train",
            vat_code="P9",
            gross_amount=D("10.90"),
            expense_account=LedgerAccount.objects.get(company=company, code="4200"),
        )
    )
    entry = TimeEntry.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        date=dt.date(2026, 11, 5),
        hours=D(3),
        description="Workshop",
        hourly_rate=D(95),
    )
    return {"invoice": inv, "bill": bill, "expense": exp, "time": entry}


def test_every_screen_renders(owner, books, sample):
    company = books["company"]
    acc = LedgerAccount.objects.get(company=company, system_key="bank")
    urls = [
        reverse(item.url_name) for section in NAVIGATION for item in section.items if item.url_name
    ] + [
        reverse("crm:create"),
        reverse("crm:detail", args=[books["customer"].pk]),
        reverse("crm:edit", args=[books["customer"].pk]),
        reverse("sales:create"),
        reverse("sales:detail", args=[sample["invoice"].pk]),
        reverse("sales:print", args=[sample["invoice"].pk]),
        reverse("purchases:bill_create"),
        reverse("purchases:bill_detail", args=[sample["bill"].pk]),
        reverse("purchases:bill_edit", args=[sample["bill"].pk]),
        reverse("purchases:expense_create"),
        reverse("purchases:expense_detail", args=[sample["expense"].pk]),
        reverse("timesheets:edit", args=[sample["time"].pk]),
        reverse("timesheets:list") + "?unbilled=1",
        reverse("timesheets:list") + f"?invoice={sample['invoice'].pk}",
        reverse("books:entry_create"),
        reverse("books:entry", args=[sample["invoice"].journal_entry_id]),
        reverse("books:account_create"),
        reverse("books:account_detail", args=[acc.pk]) + "?start=2026-11-01",
        reverse("books:account_edit", args=[acc.pk]),
        reverse("books:trial_balance"),
        reverse("books:vat_period", args=[2026, 4]),
        reverse("books:vat_period", args=[2025, 1]),
        reverse("sales:invoices") + "?status=overdue&q=Klant",
        reverse("purchases:bills") + "?status=open",
        reverse("crm:customers") + "?q=klant&archived=1",
        reverse("books:journal") + "?q=JE&source=invoice",
    ]
    for url in urls:
        response = owner.get(url, follow=True)  # year screens redirect to this year
        assert response.status_code == 200, url
        assert "/login/" not in response.request["PATH_INFO"], url


def test_dashboard_shows_ledger_figures(owner, books, sample):
    html = owner.get("/").content.decode()
    assert "€ 242,00" in html  # open receivable: 2 x 100 + 21% VAT


def test_create_contact_invoice_and_finalise_through_forms(owner, books):
    r = owner.post(
        reverse("crm:create"),
        {
            "name": "Nieuwe Klant B.V.",
            "is_customer": "on",
            "country": "nl",
            "payment_terms_days": 30,
            "is_active": "on",
        },
    )
    contact = Contact.objects.get(name="Nieuwe Klant B.V.")
    assert r.status_code == 302 and contact.country == "NL"
    s21 = default_tax_rate(books["company"], "S21").pk
    data = {
        "contact": contact.pk,
        "issue_date": "2026-11-10",
        "due_date": "",
        "reference": "PO-1",
        "notes": "",
        "lines-TOTAL_FORMS": "2",
        "lines-INITIAL_FORMS": "0",
        "lines-MIN_NUM_FORMS": "0",
        "lines-MAX_NUM_FORMS": "1000",
        "lines-0-description": "Advice",
        "lines-0-quantity": "4",
        "lines-0-unit_price": "125.00",
        "lines-0-tax_rate": s21,
        "lines-0-revenue_account": "",
        "lines-1-description": "",
        "lines-1-quantity": "1",
        "lines-1-unit_price": "",
        "lines-1-tax_rate": s21,
        "lines-1-revenue_account": "",
        "finalise": "1",
    }
    r = owner.post(reverse("sales:create"), data)
    inv = Invoice.objects.get(contact=contact)
    assert r.status_code == 302
    assert inv.number == "2026-0001" and inv.total == D("605.00")
    r = owner.post(reverse("sales:pay", args=[inv.pk]), {"date": "2026-11-20"})
    inv.refresh_from_db()
    assert inv.status == Invoice.Status.PAID
    r = owner.post(reverse("sales:credit", args=[inv.pk]))
    note = Invoice.objects.get(kind=Invoice.Kind.CREDIT_NOTE)
    assert r.url == reverse("sales:edit", args=[note.pk])


def test_time_to_invoice_through_screens(owner, books):
    r = owner.post(
        reverse("timesheets:create"),
        {
            "date": "2026-11-03",
            "contact": books["customer"].pk,
            "hours": "2.5",
            "description": "Sprint review",
            "hourly_rate": "",
            "billable": "on",
        },
    )
    entry = TimeEntry.objects.get()
    assert r.status_code == 302 and entry.hourly_rate == D("95.00")
    r = owner.post(reverse("timesheets:invoice"), {"contact": books["customer"].pk})
    entry.refresh_from_db()
    line = entry.invoice_line
    assert line is not None
    assert r.url == reverse("sales:detail", args=[line.invoice_id])


def test_bill_and_expense_through_forms(owner, books):
    acc = LedgerAccount.objects.get(company=books["company"], code="4310")
    r = owner.post(
        reverse("purchases:bill_create"),
        {
            "contact": books["eu_supplier"].pk,
            "supplier_reference": "INV-77",
            "bill_date": "2026-11-05",
            "due_date": "",
            "notes": "",
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "0",
            "lines-MAX_NUM_FORMS": "1000",
            "lines-0-description": "Licence",
            "lines-0-expense_account": acc.pk,
            "lines-0-tax_rate": default_tax_rate(books["company"], "PEU").pk,
            "lines-0-net_amount": "49.00",
            "approve": "1",
        },
    )
    bill = Bill.objects.get()
    assert r.status_code == 302 and bill.status == Bill.Status.OPEN and bill.total == D("49.00")
    r = owner.post(
        reverse("purchases:expense_create"),
        {
            "date": "2026-11-05",
            "merchant": "Coolblue",
            "description": "Mouse",
            "expense_account": LedgerAccount.objects.get(company=books["company"], code="4300").pk,
            "tax_rate": default_tax_rate(books["company"], "P21").pk,
            "gross_amount": "36.30",
            "paid_from": "bank",
        },
    )
    assert Expense.objects.get().vat_amount == D("6.30")


def test_manual_entry_and_reversal(owner, books):
    company = books["company"]
    bank = LedgerAccount.objects.get(company=company, system_key="bank")
    capital = LedgerAccount.objects.get(company=company, system_key="share_capital")
    base = {
        "date": "2026-01-01",
        "description": "Opening balance",
        "reference": "",
        "form-TOTAL_FORMS": "2",
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "2",
        "form-MAX_NUM_FORMS": "1000",
        "form-0-account": bank.pk,
        "form-0-debit": "1000",
        "form-0-credit": "",
        "form-1-account": capital.pk,
        "form-1-debit": "",
        "form-1-credit": "900",
    }
    r = owner.post(reverse("books:entry_create"), base)
    assert r.status_code == 200 and "must be equal" in r.content.decode()
    r = owner.post(reverse("books:entry_create"), {**base, "form-1-credit": "1000"})
    entry = JournalEntry.objects.get(company=company)
    assert r.status_code == 302
    owner.post(reverse("books:entry_reverse", args=[entry.pk]))
    assert JournalEntry.objects.filter(reversal_of=entry).exists()


def test_read_only_role_cannot_write(client, books):
    from ledgerax.tenancy.models import Membership

    Membership.objects.filter(user=books["bob"], company=books["company"]).update(role="read_only")
    client.force_login(books["bob"])
    assert client.get(reverse("crm:customers")).status_code == 200
    r = client.post(
        reverse("crm:create"),
        {"name": "X", "is_customer": "on", "country": "NL", "payment_terms_days": 30},
    )
    assert r.status_code == 403
    assert not Contact.objects.filter(name="X").exists()


def test_other_company_data_is_not_reachable(owner, books):
    from ledgerax.books.chart import ensure_chart

    other = books["acme_hold"]
    ensure_chart(other)
    foreign = Contact.objects.create(account=other.account, company=other, name="Holding klant")
    assert owner.get(reverse("crm:detail", args=[foreign.pk])).status_code == 404


def test_company_details_editable_by_owner(owner, books):
    r = owner.post(
        reverse("web:company"),
        {
            "name": "Acme Ops B.V.",
            "kvk_number": "12345678",
            "vat_number": "NL123456789B01",
            "address_line": "Damrak 1",
            "postal_code": "1012 LG",
            "city": "Amsterdam",
            "email": "info@acme.test",
            "iban": "NL91ABNA0417164300",
        },
    )
    assert r.status_code == 302
    books["company"].refresh_from_db()
    assert books["company"].iban == "NL91ABNA0417164300"
