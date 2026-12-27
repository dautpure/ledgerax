"""Pay runs, bookings, the DGA salary check, the management fee and the payroll screens."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, VatUnity, VatUnityMember
from ledgerax.books.posting import PostingError
from ledgerax.books.reports import balance
from ledgerax.books.vat import VatCode
from ledgerax.core.rls import tenant_context
from ledgerax.payroll import dga, fees, services
from ledgerax.payroll.forms import EmployeeForm
from ledgerax.payroll.models import Employee, ManagementAgreement, PayRun, Payslip
from ledgerax.payroll.rates import rates_for

D = Decimal


@pytest.fixture
def group(books):
    """Acme Holding employs the DGA, who runs Acme Ops; Ops has one employee."""
    hold, ops = books["acme_hold"], books["acme_ops"]
    ensure_chart(hold)
    dga_emp = Employee.objects.create(
        account=hold.account,
        company=hold,
        number="001",
        name="Dana DGA",
        start_date=dt.date(2026, 1, 1),
        monthly_salary=D("4000.00"),
        is_director=True,
        is_dga=True,
        works_at=ops,
    )
    staff = Employee.objects.create(
        account=ops.account,
        company=ops,
        number="001",
        name="Sam Staff",
        start_date=dt.date(2025, 6, 1),
        monthly_salary=D("3000.00"),
    )
    return {**books, "hold": hold, "ops": ops, "dga": dga_emp, "staff": staff}


def test_prepare_book_and_undo(group):
    ops = group["ops"]
    run = services.prepare(ops, 2026, 1)
    assert run.payslips.count() == 1 and run.pay_date == dt.date(2026, 1, 25)
    slip = run.payslips.get()
    services.book(run, group["alice"])
    run.refresh_from_db()
    assert run.entry is not None
    assert run.is_booked and run.entry.source == JournalEntry.Source.PAYROLL
    assert balance(ops, "net_wages") == -slip.net_pay
    assert balance(ops, "wage_tax") == -(slip.wage_tax + slip.employer_premiums)
    assert balance(ops, "holiday_reserve") == -slip.holiday_accrual
    assert balance(ops, "salaries") == slip.salary
    with pytest.raises(PostingError, match="booked"):
        services.prepare(ops, 2026, 1)
    services.undo(run)
    run.refresh_from_db()
    assert not run.is_booked and balance(ops, "net_wages") == 0


def test_runs_are_booked_in_order_and_holiday_reserve_is_paid_in_may(group):
    ops = group["ops"]
    for month in range(1, 6):
        services.prepare(ops, 2026, month)
    may = PayRun.objects.get(company=ops, year=2026, month=5)
    with pytest.raises(PostingError, match="first"):
        services.book(may)
    for month in range(1, 6):
        services.book(PayRun.objects.get(company=ops, year=2026, month=month))
    slip = may.payslips.get()
    assert slip.holiday_paid == D("1200.00")  # 5 x 240
    assert balance(ops, "holiday_reserve") == 0
    with pytest.raises(PostingError, match="later"):
        services.undo(PayRun.objects.get(company=ops, year=2026, month=4))


def test_override_survives_recalculation_and_employee_leaving_drops_out(group):
    ops = group["ops"]
    run = services.prepare(ops, 2026, 2)
    slip = run.payslips.get()
    slip.overrides = {"wage_tax": "500.00"}
    services.recalculate(slip)
    services.prepare(ops, 2026, 2)
    assert run.payslips.get().wage_tax == D("500.00")
    staff = group["staff"]
    staff.end_date = dt.date(2026, 1, 31)
    staff.save()
    assert services.prepare(ops, 2026, 2).payslips.count() == 0
    assert "no payslips" in services.check(run)[0]


def test_jaaropgave_and_wkr(group):
    ops = group["ops"]
    for month in (1, 2):
        run = services.prepare(ops, 2026, month)
        slip = run.payslips.get()
        slip.wkr_perks = D("10000.00")
        services.recalculate(slip)
        services.book(run)
    services.prepare(ops, 2026, 3)  # draft: left out
    s = services.year_statement(group["staff"], 2026)
    assert s.months == 2 and s.totals.taxable_wage == D("6000.00")
    assert s.first == dt.date(2026, 1, 1) and s.tax_credit
    o = services.wkr_overview(ops, 2026)
    assert o.free_space == D("115.20")  # 1.92% of 6,000
    assert o.excess == D("19884.80") and o.levy == D("15907.84")


def test_customary_salary_check(group):
    d = group["dga"]
    o = dga.evaluate(dga.check_for(d, 2026))
    assert o.norm == D(58000) and o.required == D(58000)
    assert o.planned == D("51840.00") and o.shortfall == D("6160.00") and not o.ok
    # Another employee in the group earning more sets the bar.
    group["staff"].monthly_salary = D("6000.00")
    group["staff"].save()
    o = dga.evaluate(dga.check_for(d, 2026))
    assert o.required == D("77760.00") and "another employee" in o.basis
    # A lower comparable salary counts when it can be shown, but not below the staff salary.
    check = dga.check_for(d, 2026)
    check.comparable_salary, check.lower_justified = D(45000), True
    check.save()
    assert dga.evaluate(check).required == D("77760.00")
    group["staff"].monthly_salary = D("3000.00")
    group["staff"].save()
    assert dga.evaluate(check).required == D(45000) and dga.evaluate(check).ok


@pytest.fixture
def agreement(group):
    """The holding provides the DGA to Ops at cost plus 5%."""
    return ManagementAgreement.objects.create(
        account=group["hold"].account,
        company=group["hold"],
        client=group["ops"],
        director=group["dga"],
        start_date=dt.date(2026, 1, 1),
        fee_basis=ManagementAgreement.Basis.COST_PLUS,
        markup_pct=D("5.00"),
        other_costs=D("1200.00"),
    )


def test_fee_calculation_covers_cost_plus_margin(agreement):
    calc = fees.calculation(agreement, 2026)
    assert calc.cost.salary == D("48000.00") and calc.cost.holiday == D("3840.00")
    # A DGA: only the Zvw levy, on the salary and the holiday allowance.
    assert calc.cost.premiums == D("3162.24")  # 6.10% of 51,840
    assert calc.cost.total == D("56202.24")
    assert calc.yearly_fee == D("59012.35") and calc.monthly_fee == D("4917.70")
    assert not calc.vat_unity


def test_monthly_charge_makes_draft_invoice_and_bill(agreement, group):
    charge = fees.create_charge(agreement, 2026, 3)
    inv, bill = charge.invoice, charge.bill
    assert inv is not None and bill is not None
    line = inv.lines.get()
    assert line.revenue_account is not None
    assert inv.company == group["hold"] and inv.is_draft and inv.subtotal == D("4917.70")
    assert line.vat_code == VatCode.SALES_HIGH and inv.vat_total == D("1032.72")
    assert line.revenue_account.code == "8900"
    assert bill.company == group["ops"] and bill.lines.get().expense_account.code == "4050"
    with pytest.raises(ValueError, match="already"):
        fees.create_charge(agreement, 2026, 3)
    fees.remove_charge(charge)
    assert not ManagementAgreement.objects.get(pk=agreement.pk).charges.exists()


def test_no_vat_inside_a_vat_unity(agreement, group):
    unity = VatUnity.objects.create(
        account=group["hold"].account, name="Acme c.s.", representative=group["ops"]
    )
    for c in (group["hold"], group["ops"]):
        VatUnityMember.objects.create(account=c.account, unity=unity, company=c)
    charge = fees.create_charge(agreement, 2026, 4)
    assert charge.invoice is not None and charge.bill is not None
    assert charge.invoice.lines.get().vat_code == VatCode.SALES_UNITY
    assert charge.invoice.vat_total == 0 and charge.bill.vat_total == 0


def test_review_flags_a_fee_below_cost(agreement):
    agreement.fee_basis, agreement.monthly_fee = ManagementAgreement.Basis.FIXED, D("3000.00")
    agreement.save()
    review = fees.review_for(agreement, 2026)
    review.market_hourly_rate = D("150.00")
    o = fees.evaluate_review(review)
    assert o.fee_projected and o.fee == D("36000.00") and o.margin < 0 and not o.ok
    assert "does not cover" in o.findings[0]


def test_payroll_rows_are_isolated(group, agreement):
    services.prepare(group["ops"], 2026, 1)
    with tenant_context(group["beta"].pk):
        assert not Employee.objects.exists()
        assert not PayRun.objects.exists() and not Payslip.objects.exists()
        assert not ManagementAgreement.objects.exists()
    with tenant_context(group["acme"].pk):
        assert Employee.objects.count() == 2


def test_bsn_eleven_test(group):
    def form(bsn):
        data = {
            "name": "X",
            "number": "9",
            "start_date": "2026-01-01",
            "contract_type": "permanent",
            "hours_per_week": "40",
            "monthly_salary": "3000",
            "holiday_pct": "8",
            "pension_employee_pct": "0",
            "pension_employer_pct": "0",
            "car_contribution": "0",
            "travel_km": "0",
            "home_days": "0",
            "bsn": bsn,
        }
        return EmployeeForm(data, instance=Employee(company=group["ops"]), group=[])

    assert form("111222333").is_valid()
    assert "bsn" in form("123456789").errors


# --- Screens ------------------------------------------------------------------


def _login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def test_screens_render_for_owner(client, group, agreement):
    hold, ops = group["hold"], group["ops"]
    c = _login(client, group["alice"], hold)
    d = group["dga"]
    run = services.prepare(hold, 2026, 1)
    slip = run.payslips.get()
    pages = [
        reverse("payroll:index"),
        reverse("payroll:settings"),
        reverse("payroll:documents"),
        reverse("payroll:employees"),
        reverse("payroll:employee_create"),
        reverse("payroll:employee", args=[d.pk]),
        reverse("payroll:employment", args=[d.pk]),
        reverse("payroll:run", args=[2026, 1]),
        reverse("payroll:payslip", args=[slip.pk]),
        reverse("payroll:payslips", args=[2026, 1]),
        reverse("payroll:wage_return", args=[2026, 1]),
        reverse("payroll:jaaropgaven", args=[2026]),
        reverse("payroll:jaaropgave", args=[2026, d.pk]),
        reverse("payroll:wkr", args=[2026]),
        reverse("payroll:salary_checks", args=[2026]),
        reverse("payroll:salary_check", args=[2026, d.pk]),
        reverse("payroll:salary_check_print", args=[2026, d.pk]),
        reverse("payroll:salary_resolution", args=[2026, d.pk]),
        reverse("payroll:agreements"),
        reverse("payroll:agreement_create"),
        reverse("payroll:agreement", args=[agreement.pk]),
        reverse("payroll:agreement_edit", args=[agreement.pk]),
        reverse("payroll:agreement_print", args=[agreement.pk]),
        reverse("payroll:calculation_print", args=[agreement.pk, 2026]),
        reverse("payroll:review", args=[agreement.pk, 2026]),
        reverse("payroll:review_print", args=[agreement.pk, 2026]),
    ]
    for url in pages:
        assert c.get(url).status_code == 200, url
    # The client company sees the agreement read-only.
    _login(client, group["alice"], ops)
    assert c.get(reverse("payroll:agreement", args=[agreement.pk])).status_code == 200
    assert c.get(reverse("payroll:agreement_edit", args=[agreement.pk])).status_code == 403


def test_buttons_work_through_the_web(client, group, agreement):
    hold = group["hold"]
    c = _login(client, group["alice"], hold)
    assert c.post(reverse("payroll:run_prepare", args=[2026, 1])).status_code == 302
    run = PayRun.objects.get(company=hold, year=2026, month=1)
    slip = run.payslips.get()
    r = c.post(reverse("payroll:payslip", args=[slip.pk]), {
        "bonus": "1000", "travel_km": "0", "home_days": "0", "other_allowance": "0",
        "wkr_perks": "0", "notes": "", "o_wage_tax": "1234,50",
    })  # fmt: skip
    assert r.status_code == 302
    slip.refresh_from_db()
    assert slip.bonus == D("1000.00") and slip.wage_tax == D("1234.50")
    c.post(reverse("payroll:run_book", args=[2026, 1]))
    run.refresh_from_db()
    assert run.is_booked
    c.post(reverse("payroll:run_undo", args=[2026, 1]))
    run.refresh_from_db()
    assert not run.is_booked
    c.post(reverse("payroll:charge_create", args=[agreement.pk, 2026, 1]))
    assert agreement.charges.count() == 1


def test_members_cannot_see_salaries(client, group):
    c = _login(client, group["bob"], group["ops"])
    assert c.get(reverse("payroll:index")).status_code == 403
    assert c.get(reverse("payroll:employees")).status_code == 403


def test_screens_add_cents_correctly(client, group):
    """Sums on the screens keep their cents (Django's add filter would drop them)."""
    ops = group["ops"]
    staff = group["staff"]
    staff.pension_employee_pct, staff.pension_employer_pct = D("5"), D("10")
    staff.save()
    run = services.prepare(ops, 2026, 1)
    slip = run.payslips.get()
    assert slip.pension_employee % 1 and slip.tax_credits % 1  # both have cents
    c = _login(client, group["alice"], ops)
    run_page = c.get(reverse("payroll:run", args=[2026, 1])).content.decode()
    pension = slip.pension_employee + slip.pension_employer
    assert f"{pension:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") in run_page
    slip_page = c.get(reverse("payroll:payslip", args=[slip.pk])).content.decode()
    credits = f"{slip.tax_credits:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    assert credits in slip_page


def test_saving_forms_returns_to_the_same_page(client, group, agreement):
    """After Save, the salary check and the fee review reload themselves (no 404)."""
    hold, d = group["hold"], group["dga"]
    c = _login(client, group["alice"], hold)
    url = reverse("payroll:salary_check", args=[2026, d.pk])
    r = c.post(url, {"comparable_salary": "59000", "comparable_description": "Survey"})
    assert r.status_code == 302 and r["Location"] == url
    assert c.get(r["Location"]).status_code == 200
    assert d.salary_checks.get(year=2026).comparable_salary == D("59000")
    url = reverse("payroll:review", args=[agreement.pk, 2026])
    r = c.post(url, {"market_hourly_rate": "125", "market_source": "x", "functions": "y",
                     "conclusion": "z", "reviewed_on": "2026-12-01"})  # fmt: skip
    assert r.status_code == 302 and r["Location"] == url


def test_company_km_rate_setting(client, group):
    ops = group["ops"]
    c = _login(client, group["alice"], ops)
    url = reverse("payroll:settings")
    data = {"payroll_tax_number": "", "whk_rate": "", "holiday_pay_month": "5", "pay_day": "25"}
    # Cents typed as euros are refused.
    r = c.post(url, {**data, "km_rate": "19"})
    assert r.status_code == 200 and "euros per kilometre" in r.content.decode()
    assert c.post(url, {**data, "km_rate": "0.30"}).status_code == 302
    assert services.profile_for(ops).km_rate == D("0.30")
    assert services.profile_for(group["hold"]).km_rate == D("0.23")

    Employee.objects.filter(company=ops).update(travel_km=D("400"))
    run = services.prepare(ops, 2026, 1)
    slip = run.payslips.all()[0]
    assert slip.travel_allowance == D("100.00") and slip.travel_taxed == D("20.00")
    page = c.get(reverse("payroll:payslips", args=[2026, 1])).content.decode()
    assert "Travel allowance above the tax-free maximum" in page
    # The entry balances, with the taxed part among the staff allowances.
    services.book(run)
    run.refresh_from_db()
    n = run.payslips.count()
    assert run.entry is not None
    allowances = run.entry.lines.filter(ledger_account=system_account(ops, "staff_allowances"))
    assert sum(line.debit for line in allowances) == n * D("120.00")

    # A changed rate leaves booked payslips alone.
    c.post(url, {**data, "km_rate": "0.19"})
    slip.refresh_from_db()
    assert slip.travel_rate == D("0.30")
    later = services.prepare(ops, 2026, 2).payslips.all()[0]
    assert later.travel_allowance == D("76.00") and later.travel_taxed == 0


def test_saving_one_payslip_keeps_the_yearly_premium_maximum(client, group):
    ops = group["ops"]
    c = _login(client, group["alice"], ops)
    Employee.objects.filter(company=ops).update(monthly_salary=D("10000.00"))
    services.prepare(ops, 2026, 1)
    slip = services.prepare(ops, 2026, 2).payslips.all()[0]
    figures = ("zvw_wage", "sv_wage", "awf", "aof", "whk", "zvw")
    before = {f: getattr(slip, f) for f in figures}
    # January used its twelfth of the maximum, so February has one twelfth left.
    twelfth = (rates_for(2026)[0].max_premium_wage / 12).quantize(D("0.01"))
    assert abs(slip.zvw_wage - twelfth) <= D("0.01")

    r = c.post(reverse("payroll:payslip", args=[slip.pk]), {
        "bonus": "0", "travel_km": "0", "home_days": "0", "other_allowance": "0",
        "wkr_perks": "0", "notes": "Checked",
    })  # fmt: skip
    assert r.status_code == 302
    slip.refresh_from_db()
    assert slip.notes == "Checked"
    assert {f: getattr(slip, f) for f in figures} == before
