"""Owner screens of an eenmanszaak: income tax, hours, private account, year-end, BV move."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import FiscalYear, JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, PostingError, period_for, post_entry
from ledgerax.books.reports import balance
from ledgerax.books.vat_return import build_return
from ledgerax.books.year_end import close_year, fiscal_year
from ledgerax.compliance.calendar import wanted_tasks
from ledgerax.core.rls import tenant_context
from ledgerax.demo.factories import CompanyFactory, MembershipFactory
from ledgerax.owner import conversion, private
from ledgerax.owner.hours import progress
from ledgerax.owner.income_tax import calculate, estimate_for
from ledgerax.owner.models import BvConversion, HoursEntry, IncomeTaxYear, PrivateUse
from ledgerax.owner.rates import RATES, rates_for
from ledgerax.purchases.models import Expense
from ledgerax.purchases.services import post_expense
from ledgerax.tenancy.models import Company, Membership

D = Decimal
LF = Company.LegalForm


@pytest.fixture
def sole(two_tenants):
    """Alice's eenmanszaak in the Acme account, with its chart, added in 2020."""
    company: Company = CompanyFactory(  # type: ignore[assignment]
        account=two_tenants["acme"], name="Alice Advies", legal_form=LF.EENMANSZAAK
    )
    Company.objects.filter(pk=company.pk).update(created_at=dt.datetime(2020, 1, 1, tzinfo=dt.UTC))
    company.refresh_from_db()
    MembershipFactory(company=company, user=two_tenants["alice"], role=Membership.Role.OWNER)
    ensure_chart(company)
    return company


def _book(company, day, account_key, amount, text="Sale", *, code=None):
    """Post revenue (positive) or a cost (negative) against the bank."""
    acc = (
        LedgerAccount.objects.get(company=company, code=code)
        if code
        else system_account(company, account_key)
    )
    bank = system_account(company, "bank")
    if amount >= 0:
        lines = [Line(bank, debit=amount), Line(acc, credit=amount)]
    else:
        lines = [Line(acc, debit=-amount), Line(bank, credit=-amount)]
    return post_entry(company, day, text, lines)


def _hours(company, user, total, year=2026):
    """Log ``total`` hours in 10-hour days from 2 January."""
    day = dt.date(year, 1, 2)
    left = D(total)
    while left > 0:
        h = min(left, D(10))
        HoursEntry.objects.create(
            account_id=company.account_id, company=company, user=user, date=day, hours=h
        )
        left -= h
        day += dt.timedelta(days=1)


def _signed_in(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def test_owner_accounts_only_for_sole_traders(sole, two_tenants):
    assert system_account(sole, "owner_capital").code == "0700"
    assert system_account(sole, "private_withdrawals").code == "0710"
    bv = two_tenants["acme_ops"]
    ensure_chart(bv)
    assert not LedgerAccount.objects.filter(company=bv, system_key="owner_capital").exists()
    assert LedgerAccount.objects.filter(company=bv, system_key="depreciation").exists()


def test_income_tax_estimate_2026(sole, two_tenants):
    _book(sole, dt.date(2026, 3, 1), "revenue", D("70000.00"))
    _book(sole, dt.date(2026, 4, 1), "general_expense", D("-10000.00"), "Costs")
    _hours(sole, two_tenants["alice"], 1300)
    inputs = estimate_for(sole, 2026)
    assert inputs.owner == two_tenants["alice"]  # the company's owner by default
    calc = calculate(inputs, today=dt.date(2026, 12, 31))
    assert calc.profit == D("60000.00") and calc.hours_met
    assert calc.self_employed == D(1200) and calc.starter_deduction == 0
    assert calc.sme_exemption == D("7467.60")
    assert calc.taxable_profit == D("51332.40")
    assert calc.box1_income == D(51332)
    assert calc.box1_tax == D("13900.67") + D("4675.84")
    assert calc.general_credit == D("1733.29")
    assert calc.labour_credit == D("4747.04")  # on 60,000, before the deductions
    assert calc.income_tax == D("12096.18")
    assert calc.zvw == D("2489.60")
    inputs.provisional_paid = D("10000.00")
    assert calculate(inputs).to_pay == D("4585.78")


@pytest.mark.parametrize(
    ("year", "profit", "credit"),
    [
        (2026, "52800.00", "5215.76"),  # credit already going down: 459 less than on 45,046.80
        (2026, "20000.00", "3487.57"),  # credit still going up: more than on the taxable profit
        (2025, "52800.00", "4965.64"),
        (2025, "20000.00", "3331.65"),
    ],
)
def test_labour_credit_uses_the_profit_before_the_deductions(
    sole, two_tenants, year, profit, credit
):
    _book(sole, dt.date(year, 3, 1), "revenue", D(profit))
    _hours(sole, two_tenants["alice"], 1300, year)
    calc = calculate(estimate_for(sole, year), today=dt.date(year, 12, 31))
    assert calc.entrepreneur_deduction > 0
    assert calc.labour_income == D(profit)
    assert calc.labour_credit == D(credit)
    # The general credit and the Zvw do follow the income after the deductions.
    assert calc.general_credit == calc.rates.general_tax_credit(calc.box1_income)
    assert calc.zvw_base == int(calc.taxable_profit)


@pytest.mark.parametrize(
    ("year", "profit", "in_top", "extra"),
    [
        (2026, "78426.00", "0", "0"),  # exactly at the threshold before the deductions
        (2026, "78526.00", "99.40", "11.87"),  # just above: only that part (whole-euro income)
        (2026, "80000.00", "1573.60", "187.89"),  # taxable income itself is below the threshold
        (2026, "120000.00", "16287.60", "1944.74"),  # all deductions in the top bracket
        (2025, "76817.00", "0", "0"),
        (2025, "120000.00", "17396.31", "2091.04"),
    ],
)
def test_deductions_count_at_a_maximum_rate(sole, two_tenants, year, profit, in_top, extra):
    _book(sole, dt.date(year, 3, 1), "revenue", D(profit))
    _hours(sole, two_tenants["alice"], 1300, year)
    calc = calculate(estimate_for(sole, year), today=dt.date(year, 12, 31))
    assert calc.deductions_in_top == D(in_top)
    assert calc.deduction_cap_tax == D(extra)
    assert calc.income_tax == calc.box1_tax + D(extra) - calc.credits_used


def test_personal_deductions_are_capped_and_a_loss_is_not(sole):
    _book(sole, dt.date(2026, 3, 1), "general_expense", D("-10000.00"), "Costs")
    inputs = estimate_for(sole, 2026)
    inputs.wages, inputs.personal_deductions = D(120000), D(5000)
    calc = calculate(inputs, today=dt.date(2026, 12, 31))
    assert calc.sme_exemption == D("-1270.00")  # makes the loss smaller, so it is no deduction
    assert calc.capped_deductions == D(5000)
    assert calc.deduction_cap_tax == D("597.00")


def test_the_page_shows_the_cap_on_deductions(client, sole, two_tenants):
    _book(sole, dt.date(2026, 3, 1), "revenue", D("120000.00"))
    _signed_in(client, two_tenants["alice"], sole)
    page = client.get("/income-tax/2026/").content.decode()
    assert "tariefsaanpassing" in page and "37.56%" in page


def test_wages_and_other_work_count_for_the_labour_credit(sole):
    _book(sole, dt.date(2026, 3, 1), "revenue", D("10000.00"))
    inputs = estimate_for(sole, 2026)
    inputs.wages, inputs.other_income = D(8000), D(2000)
    inputs.personal_deductions = D(3000)  # not labour income
    calc = calculate(inputs, today=dt.date(2026, 12, 31))
    assert calc.labour_income == D(20000)
    assert calc.labour_credit == D("3487.57")


def test_without_the_hours_no_self_employed_deduction(sole, two_tenants):
    _book(sole, dt.date(2026, 3, 1), "revenue", D("30000.00"))
    _hours(sole, two_tenants["alice"], 800)
    inputs = estimate_for(sole, 2026)
    calc = calculate(inputs, today=dt.date(2026, 12, 31))
    assert not calc.hours_met and calc.entrepreneur_deduction == 0
    assert calc.sme_exemption == D("3810.00")  # still applies
    assert any("hours criterion" in n for n in calc.notes)


def test_starter_gets_both_deductions_even_above_profit(sole, two_tenants):
    _book(sole, dt.date(2026, 3, 1), "revenue", D("800.00"))
    _hours(sole, two_tenants["alice"], 1225)
    inputs = estimate_for(sole, 2026)
    inputs.starter = True
    calc = calculate(inputs, today=dt.date(2026, 12, 31))
    assert calc.entrepreneur_deduction == D(1200) + D(2123)
    assert calc.after_deduction == D("-2523.00")  # a starter may make a loss with it
    inputs.starter = False
    assert calculate(inputs).self_employed == D("800.00")  # capped at the profit


def test_rates_fall_back_to_the_latest_year():
    rates, known = rates_for(2040)
    assert rates is RATES[max(RATES)] and not known
    assert RATES[2026].labour_tax_credit(D(132920)) == 0
    assert RATES[2026].labour_tax_credit(D(11965)) == D("995.97")


def test_hours_count_timesheets_and_the_own_log(sole, two_tenants):
    from ledgerax.crm.models import Contact
    from ledgerax.timesheets.models import TimeEntry

    alice = two_tenants["alice"]
    client = Contact.objects.create(account=sole.account, company=sole, name="Klant")
    TimeEntry.objects.create(
        account=sole.account,
        company=sole,
        user=alice,
        contact=client,
        date=dt.date(2026, 2, 3),
        hours=D(8),
        description="Work",
        hourly_rate=D(100),
    )
    _hours(sole, alice, 100)
    p = progress(sole, alice.pk, 2026, today=dt.date(2026, 7, 1))
    assert p.client == D(8) and p.other == D(100) and p.total == D(108)
    assert p.months[1].client == D(8)
    assert p.behind and p.per_week_needed > 0
    assert p.expected == D(611)  # 182 of 365 days
    p = progress(sole, alice.pk, 2026, today=dt.date(2026, 7, 1), job_hours=D(2000))
    assert not p.more_than_half


def test_private_withdrawals_and_deposits_close_into_capital(sole, two_tenants):
    _book(sole, dt.date(2025, 2, 1), "revenue", D("5000.00"))
    private.record_movement(
        sole, date=dt.date(2025, 3, 25), kind="withdrawal", amount=D("2000"), via="bank"
    )
    private.record_movement(
        sole, date=dt.date(2025, 4, 2), kind="deposit", amount=D("300"), via="cash"
    )
    with pytest.raises(PostingError):
        private.record_movement(
            sole, date=dt.date(2025, 4, 2), kind="deposit", amount=D("0"), via="cash"
        )
    assert len(private.private_lines(sole, dt.date(2025, 1, 1), dt.date(2025, 12, 31))) == 2
    fy = close_year(fiscal_year(sole, 2025))
    assert fy.closing_entry is not None
    # Result 5,000 and net private -1,700 both in the capital.
    assert balance(sole, "owner_capital") == D("-3300.00")
    assert balance(sole, "private_withdrawals") == 0 and balance(sole, "private_deposits") == 0


def test_expense_paid_privately_is_a_private_deposit(sole):
    post_expense(
        Expense(
            company=sole,
            account=sole.account,
            date=dt.date(2026, 11, 6),
            merchant="Shop",
            description="Cable",
            expense_account=LedgerAccount.objects.get(company=sole, code="4300"),
            vat_code="P21",
            gross_amount=D("12.10"),
            paid_from=Expense.PaidFrom.PRIVATE,
        )
    )
    assert balance(sole, "private_deposits") == D("-12.10")


def test_private_use_of_car_and_phone(sole):
    _book(sole, dt.date(2026, 5, 1), "car_costs", D("-12000.00"), "Fuel and lease")
    _book(sole, dt.date(2026, 5, 1), None, D("-1000.00"), "Phone", code="4320")
    row = private.private_use_for(sole, 2026)
    row.car_list_price = D("40000.00")
    row.phone_private_percent = D(20)
    row.save()
    calc = private.calculate_private_use(row)
    assert calc.car_addition == D("8800.00")  # 22% of 40,000
    assert calc.car_vat == D("1080.00")  # 2.7% of 40,000
    assert calc.phone == D("200.00")
    entry = private.book_private_use(row)
    assert entry.date == dt.date(2026, 12, 31)
    assert balance(sole, "private_withdrawals") == D("10080.00")
    ret = build_return(period_for(sole, dt.date(2026, 12, 31)))
    box = {r.box: r for r in ret.rows}
    assert box["1d"].vat == D("1080.00")
    private.undo_private_use(row)
    assert balance(sole, "private_withdrawals") == 0


def test_car_addition_is_capped_and_old_cars_pay_less_vat(sole):
    _book(sole, dt.date(2026, 5, 1), "car_costs", D("-3000.00"), "Fuel")
    row = private.private_use_for(sole, 2026)
    row.car_list_price, row.car_zero_emission = D("50000.00"), True
    row.car_first_use_year = 2020
    row.save()
    calc = private.calculate_private_use(row)
    assert calc.car_addition_full == D("9800.00")  # 18% of 30,000 + 22% of 20,000
    assert calc.car_addition == D("3000.00") and calc.notes
    assert calc.car_vat == D("750.00")  # 1.5% from the 5th year after first use


def test_no_vat_on_private_use_under_the_kor(sole):
    sole.vat_status = Company.VatStatus.KOR
    sole.save()
    row = private.private_use_for(sole, 2026)
    row.car_list_price = D("40000.00")
    row.save()
    assert private.calculate_private_use(row).car_vat == 0


def test_move_to_a_bv_carries_the_balance_over(sole, two_tenants):
    bv = two_tenants["acme_ops"]
    ensure_chart(bv)
    post_entry(
        sole,
        dt.date(2025, 1, 2),
        "Start",
        [
            Line(system_account(sole, "bank"), debit=D("15000")),
            Line(system_account(sole, "owner_capital"), credit=D("15000")),
        ],
    )
    _book(sole, dt.date(2025, 6, 1), "revenue", D("5000.00"))
    conv = BvConversion.objects.create(
        account_id=sole.account_id,
        company=sole,
        target=bv,
        conversion_date=dt.date(2026, 1, 1),
        share_capital=D("100.00"),
    )
    intent, deed = conversion.deadlines(conv)
    assert intent == dt.date(2026, 9, 30) and deed == dt.date(2027, 3, 31)
    rows = conversion.opening_balance(conv)
    assert conversion.net_assets(rows) == D("20000.00")
    conversion.carry_over(conv, two_tenants["alice"])
    conv.refresh_from_db()
    assert conv.is_carried and conv.target_entry and conv.target_entry.company == bv
    assert balance(sole, "bank") == 0
    assert balance(bv, "share_capital") == D("-100.00")
    assert balance(bv, "share_premium") == D("-19900.00")
    with pytest.raises(PostingError):
        conversion.carry_over(conv)
    conversion.undo_carry_over(conv)
    assert balance(sole, "bank") == D("20000.00") and balance(bv, "share_premium") == 0
    conv.share_capital = D("50000.00")
    with pytest.raises(PostingError, match="below the share capital"):
        conversion.carry_over(conv)


def test_taxed_move_has_shorter_deadlines(sole):
    conv = BvConversion(
        company=sole, conversion_date=dt.date(2026, 1, 1), method=BvConversion.Method.TAXED
    )
    assert conversion.deadlines(conv) == (dt.date(2026, 3, 31), dt.date(2026, 9, 30))


def test_calendar_of_a_sole_trader(sole):
    kinds = {t.kind for t in wanted_tasks(sole, dt.date(2026, 6, 15))}
    assert {"income_tax", "provisional_ib", "year_close"} <= kinds
    assert not {"annual_accounts", "kvk_filing", "vpb"} & kinds
    terms = [t for t in wanted_tasks(sole, dt.date(2026, 6, 15)) if t.key.startswith("ib-term")]
    assert terms and terms[0].link.startswith("/income-tax/")


def test_owner_screens_render(client, sole, two_tenants):
    c = _signed_in(client, two_tenants["alice"], sole)
    for url in (
        "/income-tax/2026/",
        "/hours/2026/",
        "/hours/2026/print/",
        "/private/2026/",
        "/private/2026/use/",
        "/move-to-bv/",
        "/fixed-assets/2026/",
        "/year-end/2025/",
        "/year-end/",
        "/compliance/settings/",
    ):
        resp = c.get(url)
        assert resp.status_code == 200, url
    assert client.get("/income-tax/").status_code == 302
    resp = c.post(
        "/hours/2026/",
        {"date": "2026-03-02", "hours": "3.5", "activity": "admin", "description": "VAT"},
    )
    assert resp.status_code == 302 and HoursEntry.objects.filter(company=sole).count() == 1
    resp = c.post(
        "/private/2026/",
        {"date": "2026-03-02", "kind": "withdrawal", "amount": "250", "via": "bank"},
    )
    assert resp.status_code == 302 and balance(sole, "private_withdrawals") == D("250.00")
    resp = c.post(
        "/income-tax/2026/",
        {
            "owner": two_tenants["alice"].pk,
            "profit_share": "100",
            "job_hours": "0",
            "wages": "0",
            "wage_tax_withheld": "0",
            "other_income": "0",
            "personal_deductions": "0",
            "non_deductible": "100",
            "other_adjustments": "0",
            "provisional_paid": "0",
        },
    )
    assert resp.status_code == 302
    assert IncomeTaxYear.objects.get(company=sole, year=2026).non_deductible == D("100.00")
    resp = c.post(
        "/move-to-bv/",
        {
            "target": two_tenants["acme_ops"].pk,
            "conversion_date": "2027-01-01",
            "method": "neutral",
            "share_capital": "100",
        },
    )
    assert resp.status_code == 302 and BvConversion.objects.filter(company=sole).exists()
    assert "Income tax (IB)" in c.get("/income-tax/2026/").content.decode()


def test_owner_rows_are_isolated(sole, two_tenants):
    estimate_for(sole, 2026)
    private.private_use_for(sole, 2026)
    _hours(sole, two_tenants["alice"], 10)
    with tenant_context(two_tenants["beta"].pk):
        assert not IncomeTaxYear.objects.exists()
        assert not PrivateUse.objects.exists()
        assert not HoursEntry.objects.exists()
    with tenant_context(two_tenants["acme"].pk):
        assert IncomeTaxYear.objects.count() == 1 and HoursEntry.objects.count() == 1


def test_closing_a_bv_still_goes_to_other_reserves(books):
    company = books["company"]
    _book(company, dt.date(2025, 3, 1), "revenue", D("100.00"))
    fy = close_year(fiscal_year(company, 2025))
    assert fy.status == FiscalYear.Status.CLOSED
    assert balance(company, "retained_earnings") == D("-100.00")
    assert JournalEntry.objects.filter(source=JournalEntry.Source.CLOSING).count() == 1
