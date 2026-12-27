"""Payment terms per customer and the credit check from the company's own invoices."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.bank.models import BankTransaction
from ledgerax.bank.services import default_bank_account, link_invoice
from ledgerax.crm.models import Contact
from ledgerax.sales.credit import credit_check, credit_checks
from ledgerax.sales.models import Invoice, InvoiceLine, InvoiceSettings
from ledgerax.sales.services import create_credit_note, finalise, record_payment

TODAY = dt.date(2026, 11, 30)


@pytest.fixture
def owner(client, books):
    """Alice (owner) with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def _draft(books, issued, price="100", contact="customer"):
    """A draft invoice; 14 days' term for the default customer."""
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=books[contact], issue_date=issued
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=1, unit_price=Decimal(price), vat_code="S21"
    )
    return inv


@pytest.mark.parametrize(
    ("days", "basis", "issued", "due"),
    [
        (14, "invoice_date", dt.date(2026, 11, 2), dt.date(2026, 11, 16)),
        (0, "invoice_date", dt.date(2026, 11, 2), dt.date(2026, 11, 2)),
        (30, "end_of_month", dt.date(2027, 1, 10), dt.date(2027, 2, 28)),
        (30, "end_of_month", dt.date(2026, 12, 15), dt.date(2027, 1, 31)),
        (0, "end_of_month", dt.date(2028, 2, 3), dt.date(2028, 2, 29)),
    ],
)
def test_due_date(days, basis, issued, due):
    c = Contact(payment_terms_days=days, payment_terms_basis=basis)
    assert c.due_date_for(issued) == due


def test_finalise_uses_the_customers_terms(books):
    books["customer"].payment_terms_basis = "end_of_month"
    books["customer"].save()
    assert finalise(_draft(books, dt.date(2026, 11, 2))).due_date == dt.date(2026, 11, 30)


def test_new_customer_starts_with_the_company_term(owner, books):
    company = books["company"]
    InvoiceSettings.objects.create(
        account=company.account, company=company, default_payment_days=21
    )
    page = owner.get(reverse("crm:create"))
    assert page.context["form"].initial["payment_terms_days"] == 21
    supplier = owner.get(reverse("crm:create") + "?role=supplier")
    assert "payment_terms_days" not in supplier.context["form"].initial


def test_new_customer_has_no_history(books):
    check = credit_check(books["customer"], TODAY)
    assert check.rating == "new" and check.warnings() == [] and check.average_days is None


def test_good_late_and_risky_payers(books):
    issued = dt.date(2026, 9, 1)  # due 15 September
    record_payment(finalise(_draft(books, issued)), dt.date(2026, 9, 11))
    check = credit_check(books["customer"], TODAY)
    assert (check.rating, check.average_days, check.late_count) == ("good", 10, 0)
    record_payment(finalise(_draft(books, issued)), dt.date(2026, 10, 15))  # 30 late
    check = credit_check(books["customer"], TODAY)
    assert (check.rating, check.average_late, check.late_count) == ("late", 15, 1)
    assert check.warnings() == ["They pay 15 days after the due date on average."]
    finalise(_draft(books, dt.date(2026, 10, 1)))  # due 15 October, 46 days ago
    check = credit_check(books["customer"], TODAY)
    assert check.rating == "risk" and check.days_overdue == 46
    assert check.overdue_amount == Decimal("121.00")


def test_payments_older_than_two_years_do_not_count(books):
    record_payment(finalise(_draft(books, dt.date(2026, 9, 1))), dt.date(2026, 10, 30))
    assert credit_check(books["customer"], dt.date(2028, 12, 31)).rating == "new"


def test_open_amount_counts_part_payments_and_credit_notes(books):
    company = books["company"]
    inv = finalise(_draft(books, dt.date(2026, 11, 20), "1000"))
    tx = BankTransaction.objects.create(
        account=company.account,
        company=company,
        bank_account=default_bank_account(company),
        date=dt.date(2026, 11, 25),
        amount=Decimal("210.00"),
    )
    link_invoice(tx, inv)
    assert credit_check(books["customer"], TODAY).open_amount == Decimal("1000.00")
    note = create_credit_note(finalise(_draft(books, dt.date(2026, 11, 20), "500")))
    line = note.lines.get()
    line.unit_price = Decimal("100")
    line.save()
    note.issue_date = dt.date(2026, 11, 21)
    note.save()
    finalise(note)
    assert credit_check(books["customer"], TODAY).open_amount == Decimal("1484.00")


def test_credit_limit_counts_the_new_invoice(books):
    books["customer"].credit_limit = Decimal("200")
    books["customer"].save()
    finalise(_draft(books, dt.date(2026, 11, 25)))
    check = credit_check(books["customer"], TODAY)
    assert not check.is_over_limit and check.room == Decimal("79.00") and not check.warnings()
    assert check.warnings(Decimal("121.00")) == [
        "With this invoice they owe € 242,00, above their credit limit of € 200,00."
    ]


def test_checks_for_a_list_use_a_fixed_number_of_queries(books, django_assert_num_queries):
    for issued in (dt.date(2026, 11, 1), dt.date(2026, 11, 2)):
        finalise(_draft(books, issued))
        finalise(_draft(books, issued, contact="eu_customer"))
    with django_assert_num_queries(3):
        checks = credit_checks([books["customer"], books["eu_customer"]], TODAY)
    assert all(c.open_amount == Decimal("242.00") for c in checks.values())


def test_warning_shows_everywhere_but_never_blocks(owner, books):
    contact = books["customer"]
    contact.credit_limit = Decimal("100")
    contact.save()
    today = dt.date.today()
    finalise(_draft(books, today - dt.timedelta(days=60)))
    draft = _draft(books, today)
    assert "above their credit limit" in owner.get(reverse("sales:edit", args=[draft.pk])).text
    assert "above their credit limit" in owner.get(reverse("crm:detail", args=[contact.pk])).text
    listing = owner.get(reverse("crm:customers")).text
    assert "over limit" in listing and "Payment risk" in listing
    page = owner.get(reverse("sales:detail", args=[draft.pk])).text
    assert "Credit check" in page and "This is a warning only" in page
    owner.post(reverse("sales:edit", args=[draft.pk]), {})
    r = owner.post(reverse("sales:finalise", args=[draft.pk]), follow=True)
    draft.refresh_from_db()
    assert draft.status == Invoice.Status.OPEN and "above their credit limit" in r.text


def test_negative_limit_is_refused(owner, books):
    r = owner.post(
        reverse("crm:edit", args=[books["customer"].pk]),
        {
            "name": "Klant B.V.",
            "is_customer": "on",
            "country": "NL",
            "payment_terms_days": 14,
            "credit_limit": "-5",
        },
    )
    assert r.status_code == 200
    books["customer"].refresh_from_db()
    assert books["customer"].credit_limit is None
