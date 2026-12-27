"""KOR: dates, rates, the turnover limit, purchases, what to declare, and screens."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.models import JournalLine, LedgerAccount, VatPeriod
from ledgerax.books.posting import PostingError, period_for
from ledgerax.books.reports import balance
from ledgerax.books.tax import default_tax_rate, rates_for
from ledgerax.books.vat_return import build_return, check_can_finalise, finalise_period
from ledgerax.compliance.calendar import projected_tasks
from ledgerax.modules.rules import modules_for
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.purchases.services import approve_bill, post_expense
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes import kor
from ledgerax.vatschemes.models import VatScheme
from ledgerax.vatschemes.rates import sales_rate_for, standard_sales_rate
from ledgerax.vatschemes.status import can_deduct_vat, scheme_of, status_on

D = Decimal
VS = Company.VatStatus


@pytest.fixture
def small(books):
    """Acme Ops under the KOR during 2026."""
    company = books["company"]
    VatScheme.objects.create(
        account_id=company.account_id,
        company=company,
        kor_from=dt.date(2026, 1, 1),
        kor_until=dt.date(2026, 12, 31),
    )
    return company


def _sale(company, contact, price, code, day):
    """Finalise a one-line invoice."""
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=contact, issue_date=day
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=D(1), unit_price=D(price), vat_code=code
    )
    return finalise(inv)


def _bill(company, supplier, code, net, day, number="B1"):
    """Approve a one-line bill on 4310."""
    bill = Bill.objects.create(
        account=company.account,
        company=company,
        contact=supplier,
        bill_date=day,
        supplier_reference=number,
    )
    BillLine.objects.create(
        bill=bill,
        description="Software",
        expense_account=LedgerAccount.objects.get(company=company, code="4310"),
        tax_rate=default_tax_rate(company, code),
        net_amount=D(net),
    )
    return approve_bill(bill)


def _cost(company, code="4310"):
    """Debit minus credit on a cost account."""
    lines = JournalLine.objects.filter(entry__company=company, ledger_account__code=code)
    return sum((ln.debit - ln.credit for ln in lines), D(0))


def test_the_dates_decide_the_status(small):
    assert status_on(small, dt.date(2025, 12, 31)) == VS.CHARGES
    assert status_on(small, dt.date(2026, 1, 1)) == VS.KOR
    assert status_on(small, dt.date(2026, 12, 31)) == VS.KOR
    assert status_on(small, dt.date(2027, 1, 1)) == VS.CHARGES
    small.vat_status = VS.NONE
    assert status_on(small, dt.date(2026, 6, 1)) == VS.NONE


def test_without_dates_the_switch_decides(books):
    company = books["company"]
    assert status_on(company) == VS.CHARGES
    company.vat_status = VS.KOR
    assert status_on(company, dt.date(2020, 1, 1)) == VS.KOR
    assert not can_deduct_vat(company, dt.date(2026, 1, 1))


def test_rates_under_the_kor(small, books):
    day = dt.date(2026, 5, 1)

    def code(contact, kind="service", on=day):
        return sales_rate_for(small, books[contact], on, kind).treatment

    assert code("customer") == "SKR"
    assert code("customer", on=dt.date(2027, 2, 1)) == "S21"
    # Services to EU businesses are taxed there; goods are exempt under the KOR.
    assert code("eu_customer") == "SEU"
    assert code("eu_customer", "product") == "SKR"
    books["eu_customer"].country, books["eu_customer"].vat_number = "US", ""
    assert code("eu_customer") == "SNE"
    assert standard_sales_rate(small, day).treatment == "SKR"


def test_kor_rate_is_offered_only_when_it_can_apply(books):
    company = books["company"]
    assert "SKR" not in rates_for(company, "sales").values_list("treatment", flat=True)
    company.vat_status = VS.KOR
    assert "SKR" in rates_for(company, "sales").values_list("treatment", flat=True)


def test_invoice_under_the_kor_charges_no_vat(small, books):
    day = dt.date(2026, 5, 1)
    with pytest.raises(PostingError, match="you charge no VAT"):
        _sale(small, books["customer"], "100", "S21", day)
    inv = _sale(small, books["customer"], "100", "SKR", day)
    assert inv.total == D(100) and inv.vat_total == 0
    rows = build_return(period_for(small, day)).rows
    assert not any(r.turnover or r.vat for r in rows)
    with pytest.raises(PostingError, match="doesn't apply"):
        _sale(small, books["customer"], "100", "SKR", dt.date(2027, 1, 5))


def test_the_sale_that_passes_the_limit_is_refused(small, books):
    day = dt.date(2026, 5, 1)
    first = _sale(small, books["customer"], "19000", "SKR", day)
    _sale(small, books["eu_customer"], "5000", "SEU", day)  # taxed abroad: doesn't count
    assert kor.kor_turnover(small, 2026) == D(19000)
    _sale(small, books["customer"], "1000", "SKR", day)  # exactly at the limit
    with pytest.raises(PostingError, match="over the KOR limit"):
        _sale(small, books["customer"], "0.01", "SKR", day)
    meter = kor.meters(small, 2026)[0]
    assert (meter.left, meter.is_over, meter.is_near, meter.percent) == (0, False, True, 100)
    note = create_credit_note(first)
    note.issue_date = day
    note.save()
    finalise(note)
    assert kor.kor_turnover(small, 2026) == D(1000)


def test_crediting_an_old_invoice_after_joining_keeps_its_vat(books):
    company = books["company"]
    inv = _sale(company, books["customer"], "100", "S21", dt.date(2026, 5, 1))
    VatScheme.objects.create(
        account_id=company.account_id, company=company, kor_from=dt.date(2026, 7, 1)
    )
    note = create_credit_note(inv)
    note.issue_date = dt.date(2026, 7, 3)
    note.save()
    assert finalise(note).vat_total == D(21)


def test_vat_on_purchases_becomes_cost(small, books):
    day = dt.date(2026, 5, 1)
    bill = _bill(small, books["supplier"], "P21", "100", day)
    assert bill.total == D(121)
    assert _cost(small) == D(121)
    assert balance(small, "vat_input") == 0 and balance(small, "payables") == D(-121)
    post_expense(
        Expense(
            company=small,
            user=books["alice"],
            date=day,
            merchant="Shop",
            description="Paper",
            expense_account=LedgerAccount.objects.get(company=small, code="4310"),
            tax_rate=default_tax_rate(small, "P21"),
            gross_amount=D("12.10"),
            paid_from="bank",
        ),
        books["alice"],
    )
    assert _cost(small) == D("133.10") and balance(small, "vat_input") == 0
    # Outside the KOR the VAT is deducted as before.
    _bill(small, books["supplier"], "P21", "100", dt.date(2027, 2, 1), "B2")
    assert balance(small, "vat_input") == D(21)


def test_reverse_charged_vat_is_owed_and_not_deducted(small, books):
    day = dt.date(2026, 5, 1)
    _bill(small, books["eu_supplier"], "PEU", "100", day)
    assert _cost(small) == D(121)
    assert balance(small, "payables") == D(-100)
    ret = build_return(period_for(small, day))
    boxes = {r.box: r for r in ret.rows}
    assert boxes["4b"].turnover == D(100) and boxes["4b"].vat == D(21)
    assert not boxes["5b"].vat and ret.form_payable == D(21)


def test_only_quarters_with_something_to_declare_need_a_return(small, books):
    scheme = scheme_of(small)
    _sale(small, books["customer"], "100", "SKR", dt.date(2026, 2, 1))
    _bill(small, books["eu_supplier"], "PEU", "100", dt.date(2026, 5, 1))
    _sale(small, books["eu_customer"], "300", "SEU", dt.date(2026, 8, 1))
    assert [(d.quarter, d.has_icp, d.has_reverse) for d in kor.duties(small, scheme)] == [
        (3, True, False),
        (2, False, True),
    ]
    # Q1 has postings but no return, so it doesn't hold up Q2; Q2 does hold up Q3.
    q2, q3 = period_for(small, dt.date(2026, 5, 1)), period_for(small, dt.date(2026, 8, 1))
    with pytest.raises(PostingError):
        check_can_finalise(q3)
    finalise_period(q2)
    check_can_finalise(q3)
    assert balance(small, "vat_reverse") == 0 and balance(small, "vat_settlement") == D(-21)


def test_calendar_lists_only_those_quarters(small, books):
    _bill(small, books["eu_supplier"], "PEU", "100", dt.date(2026, 5, 1))
    _sale(small, books["eu_customer"], "300", "SEU", dt.date(2026, 8, 1))
    keys = {
        t.key
        for t in projected_tasks(small, dt.date(2026, 2, 1), dt.date(2027, 5, 1))
        if t.kind in ("vat", "icp", "oss")
    }
    assert {k for k in keys if "2026" in k} == {"vat-2026-Q2", "vat-2026-Q3", "icp-2026-Q3"}
    assert "vat-2027-Q1" in keys  # the KOR has ended by then


def test_when_the_kor_can_start_again():
    scheme = VatScheme(kor_from=dt.date(2026, 1, 1), kor_until=dt.date(2026, 5, 9))
    assert kor.earliest_return(scheme) == dt.date(2028, 1, 1)
    # Last day 31 December: outside it from 2027 on, so 2028 has to pass too.
    scheme.kor_until = dt.date(2026, 12, 31)
    assert kor.earliest_return(scheme) == dt.date(2029, 1, 1)
    assert kor.earliest_return(None) is None
    # As published: apply by 3 December for 1 January, by 3 March for 1 April.
    (option,) = kor.start_options(None, dt.date(2026, 12, 3), 1)
    assert (option.start, option.apply_by) == (dt.date(2027, 1, 1), dt.date(2026, 12, 3))
    (option,) = kor.start_options(None, dt.date(2026, 12, 4), 1)
    assert (option.start, option.apply_by) == (dt.date(2027, 4, 1), dt.date(2027, 3, 3))


def test_conflicts_after_joining_later_than_booked(books):
    company = books["company"]
    day = dt.date(2026, 5, 1)
    _sale(company, books["customer"], "100", "S21", day)
    _bill(company, books["supplier"], "P21", "100", day)
    scheme = VatScheme.objects.create(
        account_id=company.account_id, company=company, kor_from=dt.date(2026, 4, 1)
    )
    found = kor.conflicts(company, scheme)
    assert found.any and (found.charged, found.deducted) == (1, 1)
    scheme.kor_from = dt.date(2026, 7, 1)
    assert not kor.conflicts(company, scheme).any


# --- screens


@pytest.fixture
def owner(client, books):
    """Alice, signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def test_kor_screen_saves_the_dates_and_switches_the_modules(owner, books):
    company = books["company"]
    url = reverse("vatschemes:kor")
    html = owner.get(url).content.decode()
    assert "Not used: you charge VAT" in html and "apply by" in html
    today = dt.date.today()
    r = owner.post(url, {"kor_from": f"{today.year}-01-01", "kor_until": ""})
    assert r.status_code == 302
    company.refresh_from_db()
    assert company.vat_status == VS.KOR and modules_for(company).has("kor")
    html = owner.get(url).content.decode()
    assert "KOR applies" in html and "VAT &amp; KOR" in html
    assert owner.get(reverse("books:vat_period", args=[today.year, 1])).status_code == 200
    # The company screen can't contradict the dates.
    r = owner.post(url, {"kor_from": f"{today.year}-02-01", "kor_until": f"{today.year}-01-01"})
    assert r.status_code == 200 and b"before the first" in r.content
    r = owner.post(url, {"kor_from": "", "kor_until": ""})
    company.refresh_from_db()
    assert company.vat_status == VS.CHARGES


def test_company_form_refuses_a_switch_against_the_dates(small):
    from ledgerax.web.company_forms import CompanyForm

    VatScheme.objects.filter(company=small).update(kor_from=dt.date(2020, 1, 1), kor_until=None)
    form = CompanyForm(instance=small)
    assert form.initial["vat_status"] == VS.KOR
    form = CompanyForm({"name": small.name, "vat_status": VS.CHARGES}, instance=small)
    assert "KOR dates decide" in str(form.errors["vat_status"])


def test_vat_period_note_under_the_kor(owner, small):
    VatPeriod.objects.filter(company=small).delete()
    html = owner.get(reverse("books:vat_period", args=[2026, 1])).content.decode()
    assert "normally there is no VAT return" in html
