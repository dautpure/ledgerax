"""The payslip calculation: gross to net, wage tax and employer premiums.

The wage tax follows the Belastingdienst's calculation rules for automated
payrolls in a simplified form:

* Regular pay is made yearly (month times 12, whole euros down), taxed over
  the brackets, less the general and labour tax credits when the payroll tax
  credit applies, and divided by 12.
* One-off pay (holiday allowance paid out, bonus) is taxed at the marginal
  rate: the tax on the yearly wage with it, minus the tax without it. That is
  what the special-payments table (tabel bijzondere beloningen) approximates.
* Employee insurance premiums (AWf, Aof, Whk) are charged on the premium
  wage up to the maximum, applied cumulatively over the year, unless the employee is a DGA with a
  substantial interest or past state pension age. The Zvw levy applies to
  everyone.

Results can differ by a few cents from the white tables. Every figure can be
overwritten on the payslip.
"""

from __future__ import annotations

import calendar
import datetime as dt
from collections.abc import Callable
from decimal import ROUND_DOWN, Decimal

from ledgerax.core.money import ZERO, money
from ledgerax.payroll.models import Employee, PayrollProfile, Payslip
from ledgerax.payroll.rates import YearRates, bracket_tax, credit, rates_for

D = Decimal


def months_old(birth_date: dt.date, on: dt.date) -> int:
    """Age in whole months on a date.

    Args:
        birth_date: Date of birth.
        on: The date.

    Returns:
        Completed months.
    """
    months = (on.year - birth_date.year) * 12 + on.month - birth_date.month
    if on.day < birth_date.day:
        months -= 1
    return months


def reached_aow_age(employee: Employee, on: dt.date, rates: YearRates) -> bool:
    """Whether the employee is at state pension (AOW) age on a date.

    Args:
        employee: The employee.
        on: The date.
        rates: The year's figures.

    Returns:
        False when the date of birth is unknown.
    """
    if employee.birth_date is None:
        return False
    return months_old(employee.birth_date, on) >= rates.aow_age_months


def yearly_tax(annual: Decimal, rates: YearRates, *, aow: bool, credits: bool) -> Decimal:
    """Wage tax on a yearly wage after the tax credits.

    Args:
        annual: Yearly taxable wage.
        rates: The year's figures.
        aow: Use the rates for state pension age.
        credits: Apply the general and labour tax credits.

    Returns:
        The tax, never negative, unrounded.
    """
    tax = bracket_tax(annual, rates.brackets_aow if aow else rates.brackets)
    if credits:
        tax -= general_credit(annual, rates, aow=aow) + labour_credit(annual, rates, aow=aow)
    return max(D(0), tax)


def general_credit(annual: Decimal, rates: YearRates, *, aow: bool) -> Decimal:
    """General tax credit (algemene heffingskorting) for a yearly wage.

    Args:
        annual: Yearly wage.
        rates: The year's figures.
        aow: Use the amounts for state pension age.

    Returns:
        The credit, unrounded.
    """
    return credit(annual, rates.general_credit_aow if aow else rates.general_credit)


def labour_credit(annual: Decimal, rates: YearRates, *, aow: bool) -> Decimal:
    """Labour tax credit (arbeidskorting) for a yearly wage.

    Args:
        annual: Yearly wage.
        rates: The year's figures.
        aow: Use the amounts for state pension age.

    Returns:
        The credit, unrounded; zero without a wage.
    """
    if annual <= 0:
        return D(0)
    return credit(annual, rates.labour_credit_aow if aow else rates.labour_credit)


def car_addition_per_year(employee: Employee, rates: YearRates) -> Decimal:
    """Yearly taxable addition for private use of the company car, before the own contribution.

    Args:
        employee: The employee.
        rates: The year's figures.

    Returns:
        Zero without a car.
    """
    price = employee.car_list_price
    if not price:
        return D(0)
    if employee.car_electric:
        low = min(price, rates.car_electric_cap)
        return low * rates.car_rate_electric / 100 + (price - low) * rates.car_rate / 100
    return price * rates.car_rate / 100


def days_employed(employee: Employee, year: int, month: int) -> tuple[int, int]:
    """Calendar days employed in a month.

    Args:
        employee: The employee.
        year: Year.
        month: Month.

    Returns:
        Days employed and days in the month.
    """
    dim = calendar.monthrange(year, month)[1]
    first, last = dt.date(year, month, 1), dt.date(year, month, dim)
    start = max(first, employee.start_date)
    end = min(last, employee.end_date or last)
    return max(0, (end - start).days + 1), dim


def _picker(slip: Payslip) -> Callable[[str, Decimal], Decimal]:
    """A function that returns a typed-in figure if there is one, else the calculated one.

    Args:
        slip: The payslip with its ``overrides``.

    Returns:
        ``pick(field, calculated)``.
    """
    overrides = slip.overrides or {}

    def pick(name: str, value: Decimal) -> Decimal:
        """Return the override for ``name`` or ``value``, in cents."""
        if name in overrides and overrides[name] not in ("", None):
            return money(D(str(overrides[name])))
        return money(value)

    return pick


def calculate(
    slip: Payslip,
    profile: PayrollProfile,
    *,
    holiday_reserved: Decimal = ZERO,
    ytd_zvw_wage: Decimal = ZERO,
    ytd_sv_wage: Decimal = ZERO,
) -> Payslip:
    """Work out every figure of a payslip from the employee, the run and the slip's inputs.

    The inputs on the slip (bonus, kilometres, working-from-home days,
    reimbursements, WKR perks) and its ``overrides`` are kept; everything
    else is recalculated. Nothing is saved.

    Args:
        slip: The payslip, with ``run`` and ``employee`` set.
        profile: The employer's payroll settings.
        holiday_reserved: Holiday allowance reserved in earlier months and
            not yet paid out.
        ytd_zvw_wage: Zvw wage of the employee's earlier payslips this year.
        ytd_sv_wage: Premium wage of the employee's earlier payslips this year.

    Returns:
        The same payslip, filled in.
    """
    run, e = slip.run, slip.employee
    rates, _ = rates_for(run.year)
    pick = _picker(slip)
    first = dt.date(run.year, run.month, 1)
    days, dim = days_employed(e, run.year, run.month)
    part = D(days) / D(dim) if dim else D(0)
    slip.days_worked, slip.days_in_month = days, dim
    aow = reached_aow_age(e, first, rates)
    slip.aow_age = aow
    slip.insured = not e.is_dga and not aow
    slip.tax_credit = e.apply_tax_credit

    slip.salary = pick("salary", e.monthly_salary * part)
    slip.holiday_accrual = money(slip.salary * e.holiday_pct / 100)
    leaving = e.end_date is not None and e.end_date <= dt.date(run.year, run.month, dim)
    if e.holiday_monthly:
        paid = slip.holiday_accrual
    elif run.month == profile.holiday_pay_month or leaving:
        paid = holiday_reserved + slip.holiday_accrual
    else:
        paid = ZERO
    slip.holiday_paid = pick("holiday_paid", paid)

    # Company car: taxable addition less what the employee pays for it.
    addition = car_addition_per_year(e, rates) / 12 * part
    slip.car_contribution = money(e.car_contribution if e.car_list_price else ZERO)
    slip.car_addition = pick("car_addition", max(D(0), addition - slip.car_contribution))

    # Pension on the salary above the franchise, up to the maximum.
    yearly_salary = e.monthly_salary * 12 * (1 + e.holiday_pct / 100)
    franchise = e.pension_franchise if e.pension_franchise is not None else rates.pension_franchise
    base = max(D(0), min(yearly_salary, rates.max_pensionable) - franchise) / 12 * part
    slip.pension_employee = pick("pension_employee", base * e.pension_employee_pct / 100)
    slip.pension_employer = pick("pension_employer", base * e.pension_employer_pct / 100)

    special = slip.bonus + slip.holiday_paid
    # 30% ruling: up to 30% of the pay tax-free, keeping the taxable salary above the norm.
    ruling_regular = ruling_special = ZERO
    if e.ruling_30 and (e.ruling_end is None or e.ruling_end >= first):
        ruling_regular = slip.salary * 30 / 100
        if (slip.salary - ruling_regular) * 12 < rates.ruling_salary_norm:
            ruling_regular = max(D(0), slip.salary - rates.ruling_salary_norm / 12)
        ruling_special = special * 30 / 100
        cap = rates.ruling_max_salary * 30 / 100 / 12
        ruling_regular = min(ruling_regular, cap)
        ruling_special = min(ruling_special, cap - ruling_regular)
    slip.ruling_allowance = pick("ruling_allowance", ruling_regular + ruling_special)
    ruling_regular = min(money(ruling_regular), slip.ruling_allowance)
    ruling_special = slip.ruling_allowance - ruling_regular

    # Travel at the company's own rate; the part above the legal maximum is wage.
    slip.travel_rate = profile.km_rate
    travel = money(slip.travel_km * slip.travel_rate)
    slip.travel_allowance = min(travel, money(slip.travel_km * rates.km_allowance))
    slip.travel_taxed = travel - slip.travel_allowance

    regular = (
        slip.salary + slip.car_addition + slip.travel_taxed - slip.pension_employee - ruling_regular
    )
    special_taxable = max(ZERO, special - ruling_special)
    annual = (max(D(0), regular) * 12).quantize(D(1), rounding=ROUND_DOWN)
    credits = e.apply_tax_credit
    regular_tax = money(yearly_tax(annual, rates, aow=aow, credits=credits) / 12)
    special_tax = ZERO
    if special_taxable > 0:
        special_tax = money(
            yearly_tax(annual + special_taxable, rates, aow=aow, credits=credits)
            - yearly_tax(annual, rates, aow=aow, credits=credits)
        )
    slip.special_tax = special_tax
    if credits:
        slip.general_credit = money(general_credit(annual, rates, aow=aow) / 12)
        slip.labour_credit = money(labour_credit(annual, rates, aow=aow) / 12)
    else:
        slip.general_credit = slip.labour_credit = ZERO
    slip.wage_tax = pick("wage_tax", regular_tax + special_tax)
    slip.taxable_wage = money(regular + special_taxable)

    # The maximum premium wage is applied cumulatively: what is left of the
    # year's maximum up to and including this month.
    cap = rates.max_premium_wage * run.month / 12
    base = max(ZERO, slip.taxable_wage)
    slip.zvw_wage = money(min(base, max(ZERO, cap - ytd_zvw_wage)))
    slip.sv_wage = money(min(base, max(ZERO, cap - ytd_sv_wage))) if slip.insured else ZERO
    awf_rate = rates.awf_low if e.contract_type == Employee.Contract.PERMANENT else rates.awf_high
    aof_rate = rates.aof_large if profile.large_employer else rates.aof_small
    whk_rate = profile.whk_rate if profile.whk_rate is not None else rates.whk_default
    slip.awf = pick("awf", slip.sv_wage * awf_rate / 100)
    slip.aof = pick("aof", slip.sv_wage * aof_rate / 100)
    slip.whk = pick("whk", slip.sv_wage * whk_rate / 100)
    slip.zvw = pick("zvw", slip.zvw_wage * rates.zvw_employer / 100)

    slip.home_allowance = money(slip.home_days * rates.home_allowance)
    slip.net_pay = (
        slip.salary
        + slip.bonus
        + slip.holiday_paid
        + slip.travel_taxed
        + slip.tax_free_total
        - slip.wage_tax
        - slip.pension_employee
        - slip.car_contribution
    )
    return slip
