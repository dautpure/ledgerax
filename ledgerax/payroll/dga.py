"""The customary salary rule for a director-shareholder (gebruikelijkloonregeling, art. 12a Wet LB).

A DGA's salary must be at least the highest of:

* the salary in the most comparable job elsewhere;
* the highest salary of the other employees of the company and of the
  companies it is connected with (the group);
* the yearly norm amount (EUR 58,000 in 2026).

If the DGA can show the most comparable salary is lower than the norm
amount, the higher of that salary and the highest employee salary applies.
Work done for a group company counts too, so a DGA employed by the holding
who runs the operating BV is tested on the work for both.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from ledgerax.core.money import ZERO, money
from ledgerax.payroll.models import Employee, PayRun, Payslip, SalaryCheck
from ledgerax.payroll.rates import rates_for
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company


def yearly_salary(employee: Employee) -> Decimal:
    """Contract salary for a full year, including holiday allowance.

    Args:
        employee: The employee.

    Returns:
        Monthly salary times 12 plus the holiday allowance.
    """
    return money(employee.monthly_salary * 12 * (1 + employee.holiday_pct / 100))


def group_companies(company: Company) -> list[Company]:
    """The company, its parents up the chain and every company below them.

    Args:
        company: Any company in the group.

    Returns:
        The whole group the company belongs to.
    """
    top = company
    seen = {top.pk}
    while top.parent_id and top.parent_id not in seen:
        top = top.parent  # type: ignore[assignment]
        seen.add(top.pk)
    group, todo = [top], [top]
    while todo:
        children = list(Company.objects.filter(parent__in=todo).exclude(pk__in=seen))
        seen.update(c.pk for c in children)
        group.extend(children)
        todo = children
    return group


def highest_other_salary(employee: Employee, year: int) -> tuple[Decimal, Employee | None]:
    """Highest yearly salary of another employee in the DGA's group, not a DGA.

    Args:
        employee: The DGA.
        year: Calendar year.

    Returns:
        The salary and who earns it (None when there is nobody).
    """
    first, last = dt.date(year, 1, 1), dt.date(year, 12, 31)
    others = (
        Employee.objects.filter(company__in=group_companies(employee.company), is_dga=False)
        .exclude(pk=employee.pk)
        .filter(start_date__lte=last)
        .filter(Q(end_date__isnull=True) | Q(end_date__gte=first))
    )
    best: tuple[Decimal, Employee | None] = (ZERO, None)
    for e in others:
        pay = yearly_salary(e)
        if pay > best[0]:
            best = (pay, e)
    return best


def check_for(employee: Employee, year: int) -> SalaryCheck:
    """The DGA's salary check of a year, created on first use.

    Args:
        employee: The DGA.
        year: Calendar year.

    Returns:
        The check.
    """
    with system_setup():
        row, _ = SalaryCheck.objects.get_or_create(
            employee=employee, year=year, defaults={"account_id": employee.account_id}
        )
    return row


@dataclass
class Outcome:
    """Result of the customary salary check.

    Attributes:
        check: The stored inputs.
        norm: The year's norm amount.
        comparable: Most comparable salary entered, or None.
        highest_other: Highest other employee salary in the group.
        highest_other_name: Who earns it.
        required: The minimum salary that follows.
        basis: Which rule set the minimum, in plain words.
        planned: Contract salary for the year including holiday allowance.
        paid: Taxable wage of the booked payslips so far this year.
        shortfall: How much the planned salary is below the minimum.
        rates_known: False if the year's norm is not in Ledgerax yet.
    """

    check: SalaryCheck
    norm: Decimal
    comparable: Decimal | None
    highest_other: Decimal
    highest_other_name: str
    required: Decimal
    basis: str
    planned: Decimal
    paid: Decimal
    shortfall: Decimal
    rates_known: bool

    @property
    def ok(self) -> bool:
        """True when the planned salary meets the minimum."""
        return self.shortfall <= 0


def evaluate(check: SalaryCheck) -> Outcome:
    """Work out the minimum salary and compare it with the contract salary.

    Args:
        check: The DGA's check of a year.

    Returns:
        The outcome.
    """
    employee, year = check.employee, check.year
    rates, known = rates_for(year)
    norm = rates.customary_salary
    other, other_emp = highest_other_salary(employee, year)
    comparable = check.comparable_salary
    if comparable is not None and check.lower_justified and comparable < norm:
        required = max(comparable, other)
        basis = (
            "The most comparable salary, which is lower than the norm amount"
            if comparable >= other
            else "The highest salary of another employee in the group"
        )
    else:
        candidates = [
            (norm, f"The norm amount for {year}"),
            (comparable or ZERO, "The most comparable salary"),
            (other, "The highest salary of another employee in the group"),
        ]
        required, basis = max(candidates, key=lambda c: c[0])
    paid = Payslip.objects.filter(
        employee=employee, run__year=year, run__status=PayRun.Status.BOOKED
    ).aggregate(t=Coalesce(Sum("taxable_wage"), ZERO))["t"]
    planned = yearly_salary(employee)
    return Outcome(
        check=check,
        norm=norm,
        comparable=comparable,
        highest_other=other,
        highest_other_name=other_emp.name if other_emp else "",
        required=required,
        basis=basis,
        planned=planned,
        paid=paid,
        shortfall=max(ZERO, required - planned),
        rates_known=known,
    )
