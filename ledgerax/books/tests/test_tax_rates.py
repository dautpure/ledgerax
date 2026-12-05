"""Company tax rates: Dutch defaults, validation, rate changes and custom rates."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from ledgerax.books.models import TaxRate
from ledgerax.books.reports import balance, vat_summary
from ledgerax.books.tax import (
    account_rate_map,
    contact_rate_map,
    default_tax_rate,
    ensure_tax_rates,
    rates_for,
)
from ledgerax.books.vat import DEFAULT_RATE_CODES
from ledgerax.core.rls import tenant_context
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise

D = Decimal


def _invoice(books, rate, *, qty="1", price="100.00", contact=None):
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=contact or books["customer"],
        issue_date=dt.date(2026, 11, 2),
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=D(qty), unit_price=D(price), tax_rate=rate
    )
    return inv


def test_dutch_rates_are_prefilled_once(books):
    company = books["company"]
    assert ensure_tax_rates(company) == len(DEFAULT_RATE_CODES)
    assert ensure_tax_rates(company) == 0
    s21 = default_tax_rate(company, "S21")
    assert s21.rate == D("21.00") and s21.is_system and s21.box == "1a"
    assert default_tax_rate(company, "SEU").invoice_note.startswith("VAT reverse-charged")
    sales = {r.treatment for r in rates_for(company, "sales")}
    assert "S9" in sales and "P21" not in sales


def test_rate_must_fit_the_treatment(books):
    company = books["company"]
    with pytest.raises(ValidationError, match="0%"):
        TaxRate(company=company, name="x", treatment="SEU", rate=D(21)).clean()
    with pytest.raises(ValidationError, match="above 0%"):
        TaxRate(company=company, name="x", treatment="S21", rate=D(0)).clean()
    TaxRate(company=company, name="x", treatment="SOT", rate=D("13.5")).clean()
    TaxRate(company=company, name="x", treatment="PEU", rate=D(21)).clean()


def test_changed_rate_applies_to_drafts_but_not_to_final_invoices(books):
    company = books["company"]
    s9 = default_tax_rate(company, "S9")
    final = finalise(_invoice(books, s9))
    draft = _invoice(books, s9)
    s9.rate = D("10.00")
    s9.save()
    draft = finalise(draft)
    final.refresh_from_db()
    assert final.vat_total == D("9.00")
    assert draft.vat_total == D("10.00")
    # A credit note credits the VAT the invoice charged.
    note = finalise(create_credit_note(final))
    assert note.vat_total == D("9.00")
    assert note.lines.get().vat_percent == D("9.00")


def test_custom_rate_posts_to_other_rates_and_box_1c(books):
    company = books["company"]
    custom = TaxRate(company=company, name="13% special", treatment="SOT", rate=D(13))
    custom.full_clean(exclude=["company", "account"])
    custom.save()
    assert custom.position > default_tax_rate(company, "S9").position
    inv = finalise(_invoice(books, custom, price="200.00"))
    assert inv.vat_total == D("26.00")
    assert balance(company, "vat_other") == D("-26.00")
    assert inv.vat_period is not None
    boxes = {b.box: b for b in vat_summary(inv.vat_period)[0]}
    assert boxes["1c"].turnover == D("200.00") and boxes["1c"].vat == D("26.00")
    assert inv.lines.get().vat_label == "13% special"


def test_inactive_rates_leave_pickers_but_stay_on_lines(books):
    company = books["company"]
    s0 = default_tax_rate(company, "S0")
    s0.is_active = False
    s0.save()
    assert s0 not in rates_for(company, "sales")
    assert s0 in rates_for(company, "sales", include=[s0.pk])
    assert default_tax_rate(company, "S0") == s0  # never left without a rate


def test_contact_and_account_defaults(books):
    company = books["company"]
    rates = contact_rate_map(company, [books["customer"], books["eu_customer"]], "sales")
    assert rates[str(books["customer"].pk)] == {
        "rate": default_tax_rate(company, "S21").pk,
        "override": False,
    }
    assert rates[str(books["eu_customer"].pk)]["override"] is True
    meals = company.ledger_accounts.get(code="4410")
    assert account_rate_map(company)[str(meals.pk)] == default_tax_rate(company, "P9").pk


def test_tax_rates_are_isolated(books):
    ensure_tax_rates(books["company"])
    with tenant_context(books["beta"].pk):
        assert not TaxRate.objects.exists()
