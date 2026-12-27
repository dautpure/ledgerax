"""The payslip calculation: wage tax, credits, premiums and the special cases."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.mileage.rates import km_rate
from ledgerax.payroll.calc import calculate, months_old, yearly_tax
from ledgerax.payroll.models import Employee, PayrollProfile, PayRun, Payslip
from ledgerax.payroll.rates import RATES, bracket_tax, credit, rates_for

D = Decimal
ZERO = D(0)
R26 = RATES[2026]


def _employee(**kw):
    """An unsaved employee with a permanent contract from 2025."""
    base = {
        "name": "Eva",
        "number": "001",
        "start_date": dt.date(2025, 1, 1),
        "monthly_salary": D("4000.00"),
    }
    base.update(kw)
    return Employee(**base)


def _slip(
    employee, month=3, year=2026, profile=None, holiday_reserved=ZERO, ytd_zvw_wage=ZERO, **kw
):
    """Calculate an unsaved payslip."""
    run = PayRun(year=year, month=month, pay_date=dt.date(year, month, 25))
    slip = Payslip(run=run, employee=employee, **kw)
    return calculate(
        slip,
        profile or PayrollProfile(),
        holiday_reserved=holiday_reserved,
        ytd_zvw_wage=ytd_zvw_wage,
        ytd_sv_wage=ytd_zvw_wage,
    )


def test_brackets_and_credits_2026():
    assert bracket_tax(D(38883), R26.brackets) == D(38883) * D("0.3575")
    assert credit(D(20000), R26.general_credit) == D(3115)
    assert credit(D(78426), R26.general_credit) < 1
    assert credit(D(11965), R26.labour_credit) == pytest.approx(D(996), abs=1)
    assert credit(D(25845), R26.labour_credit) == pytest.approx(D(5300), abs=1)
    assert credit(D(45592), R26.labour_credit) == pytest.approx(D(5685), abs=1)
    assert credit(D(140000), R26.labour_credit) == 0
    assert yearly_tax(D(10000), R26, aow=False, credits=True) == 0
    assert rates_for(2031) == (R26, False)


def test_regular_employee():
    s = _slip(_employee())
    # 48,000 a year: 13,900.67 + 3,424.35 tax, less 1,946.47 general and 5,528.24 labour credit.
    assert s.taxable_wage == D("4000.00")
    assert s.wage_tax == D("820.86")
    assert s.general_credit == D("162.21") and s.labour_credit == D("460.69")
    assert (s.awf, s.aof, s.whk, s.zvw) == (D("109.60"), D("250.80"), D("60.80"), D("244.00"))
    assert s.holiday_accrual == D("320.00") and s.holiday_paid == 0
    assert s.net_pay == D("3179.14")
    assert s.insured and not s.aow_age


def test_no_tax_credit_and_flexible_contract():
    e = _employee(apply_tax_credit=False, contract_type=Employee.Contract.FLEXIBLE)
    s = _slip(e)
    assert s.general_credit == 0 and s.wage_tax == D("1443.75")
    assert s.awf == D("309.60")


def test_dga_pays_no_employee_insurance_and_premium_wage_is_capped():
    e = _employee(is_dga=True, monthly_salary=D("8000.00"))
    s = _slip(e)
    assert not s.insured
    assert s.awf == s.aof == s.whk == 0 and s.sv_wage == 0
    assert s.zvw_wage == D("8000.00")  # cumulative: March's maximum is 3/12 of 79,409
    capped = _slip(e, ytd_zvw_wage=D("16000.00"))
    assert capped.zvw_wage == D("3852.25") and capped.zvw == D("234.99")


def test_large_employer_and_own_whk_rate():
    s = _slip(_employee(), profile=PayrollProfile(large_employer=True, whk_rate=D("0.80")))
    assert s.aof == D("305.20") and s.whk == D("32.00")


def test_holiday_allowance_paid_in_may_with_special_rate():
    s = _slip(_employee(), month=5, holiday_reserved=D("1280.00"))
    assert s.holiday_paid == D("1600.00")
    # Taxed at the marginal rate on top of 48,000 a year: 37.56% + 6.51% labour credit phase-out
    # + 6.398% general credit phase-out.
    assert s.special_tax == D("807.49")  # 1,600 x 50.468%
    assert s.wage_tax == D("820.86") + s.special_tax
    monthly = _slip(_employee(holiday_monthly=True))
    assert monthly.holiday_paid == monthly.holiday_accrual == D("320.00")


def test_part_month_is_pro_rata():
    s = _slip(_employee(start_date=dt.date(2026, 3, 17)))
    assert (s.days_worked, s.days_in_month) == (15, 31)
    assert s.salary == D("1935.48")


def test_leaving_pays_out_the_reserve():
    s = _slip(_employee(end_date=dt.date(2026, 3, 31)), holiday_reserved=D("640.00"))
    assert s.holiday_paid == D("960.00")


def test_company_car_and_own_contribution():
    e = _employee(car_list_price=D("40000.00"), car_contribution=D("100.00"))
    s = _slip(e)
    assert s.car_addition == D("633.33")  # 22% of 40,000 / 12 - 100
    assert s.taxable_wage == D("4633.33")
    assert s.car_contribution == D("100.00")
    electric = _slip(_employee(car_list_price=D("40000.00"), car_electric=True))
    assert electric.car_addition == D("633.33")  # 18% of 30,000 + 22% of 10,000


def test_pension_above_franchise_reduces_taxable_wage():
    e = _employee(pension_employee_pct=D("5.000"), pension_employer_pct=D("10.000"))
    s = _slip(e)
    base = (D("4000") * 12 * D("1.08") - R26.pension_franchise) / 12
    assert s.pension_employee == (base * D("0.05")).quantize(D("0.01"))
    assert s.pension_employer == (base * D("0.10")).quantize(D("0.01"))
    assert s.taxable_wage == D("4000.00") - s.pension_employee


def test_thirty_percent_ruling():
    s = _slip(_employee(monthly_salary=D("8000.00"), ruling_30=True))
    assert s.ruling_allowance == D("2400.00") and s.taxable_wage == D("5600.00")
    # Near the salary norm only the part above it is tax-free.
    low = _slip(_employee(monthly_salary=D("5000.00"), ruling_30=True))
    assert low.taxable_wage == (R26.ruling_salary_norm / 12).quantize(D("0.01"))
    ended = _slip(_employee(ruling_30=True, ruling_end=dt.date(2025, 12, 31)))
    assert ended.ruling_allowance == 0


def test_state_pension_age():
    assert months_old(dt.date(1959, 1, 10), dt.date(2026, 4, 10)) == 807
    e = _employee(birth_date=dt.date(1950, 6, 1))
    s = _slip(e)
    assert s.aow_age and not s.insured and s.awf == 0 and s.zvw > 0
    assert s.wage_tax < _slip(_employee()).wage_tax


def test_tax_free_allowances_and_overrides():
    s = _slip(
        _employee(),
        travel_km=D("400"),
        home_days=8,
        other_allowance=D("50.00"),
        wkr_perks=D("25.00"),
        bonus=D("500.00"),
        overrides={"wage_tax": "900.00", "zvw": "0"},
    )
    assert s.travel_allowance == D("92.00") and s.home_allowance == D("19.60")
    assert s.wage_tax == D("900.00") and s.zvw == 0
    assert s.special_tax > 0  # calculated, even though the total was typed over
    assert s.net_pay == D("4000") + D("500") + D("92.00") + D("19.60") + D("75.00") - D("900.00")


def test_travel_is_paid_at_the_company_rate():
    s = _slip(_employee(), profile=PayrollProfile(km_rate=D("0.19")), travel_km=D("400"))
    assert s.travel_rate == D("0.19")
    assert s.travel_allowance == D("76.00") and s.travel_taxed == 0
    assert s.wage_tax == _slip(_employee()).wage_tax


def test_travel_at_the_legal_maximum_is_tax_free():
    assert R26.km_allowance == km_rate(2026)[0] == D("0.25")
    s = _slip(_employee(), profile=PayrollProfile(km_rate=D("0.25")), travel_km=D("400"))
    assert s.travel_allowance == D("100.00") and s.travel_taxed == 0


def test_travel_above_the_legal_maximum_is_taxed_as_wage():
    plain = _slip(_employee())
    s = _slip(_employee(), profile=PayrollProfile(km_rate=D("0.30")), travel_km=D("400"))
    assert s.travel_allowance == D("100.00") and s.travel_taxed == D("20.00")
    assert s.taxable_wage == plain.taxable_wage + D("20.00")
    assert s.sv_wage == plain.sv_wage + D("20.00")
    assert s.wage_tax > plain.wage_tax
    assert s.holiday_accrual == plain.holiday_accrual
    assert s.net_pay == s.gross_total + s.travel_allowance - s.wage_tax
    assert s.gross_total == D("4020.00")
