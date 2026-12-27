"""Pay runs: prepare the payslips, book them, and the wage tax, jaaropgave and WKR figures.

Booking a pay run posts one entry dated on the pay date:

* debit salaries (4000) with salary and one-off pay, holiday allowance cost
  (4020) with the allowance earned, employer premiums (4010), pension costs
  (4030) and tax-free allowances (4040);
* debit the holiday allowance reserve (1840) with what is paid out, credit it
  with what is earned;
* credit wage tax and premiums payable (1820), pension payable (1850), the
  car costs (4200) with the employees' own contributions, and net wages
  payable (1830).

The net wages and the wage tax are paid from the bank; link those payments
on the bank screen. Undoing reverses the entry.
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.year_end import add_months
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.payroll.calc import calculate
from ledgerax.payroll.models import (
    Employee,
    PayrollProfile,
    PayRun,
    Payslip,
    WkrBenefit,
    WkrYear,
)
from ledgerax.payroll.rates import rates_for
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Payslip amounts added up for run totals, wage tax figures and the jaaropgave.
SUM_FIELDS = (
    "salary",
    "bonus",
    "holiday_paid",
    "holiday_accrual",
    "car_addition",
    "car_contribution",
    "ruling_allowance",
    "pension_employee",
    "pension_employer",
    "taxable_wage",
    "sv_wage",
    "zvw_wage",
    "wage_tax",
    "special_tax",
    "general_credit",
    "labour_credit",
    "awf",
    "aof",
    "whk",
    "zvw",
    "travel_allowance",
    "travel_taxed",
    "home_allowance",
    "other_allowance",
    "wkr_perks",
    "net_pay",
)


def profile_for(company: Company) -> PayrollProfile:
    """A company's payroll settings, created with defaults on first use.

    Args:
        company: The employer.

    Returns:
        The settings.
    """
    with system_setup():
        profile, _ = PayrollProfile.objects.get_or_create(
            company=company, defaults={"account_id": company.account_id}
        )
    return profile


def month_end(year: int, month: int) -> dt.date:
    """Last day of a month.

    Args:
        year: Year.
        month: Month.

    Returns:
        The date.
    """
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def return_due_date(year: int, month: int) -> dt.date:
    """Deadline for filing and paying the wage tax return of a month.

    Args:
        year: Year.
        month: Month.

    Returns:
        The last day of the next month.
    """
    nxt = add_months(dt.date(year, month, 1), 1)
    return month_end(nxt.year, nxt.month)


def employees_in(company: Company, year: int, month: int) -> list[Employee]:
    """Employees with at least one working day in a month.

    Args:
        company: The employer.
        year: Year.
        month: Month.

    Returns:
        The employees.
    """
    first, last = dt.date(year, month, 1), month_end(year, month)
    return list(
        Employee.objects.filter(company=company, start_date__lte=last).filter(
            Q(end_date__isnull=True) | Q(end_date__gte=first)
        )
    )


def holiday_reserved(employee: Employee, year: int, month: int) -> Decimal:
    """Holiday allowance earned in earlier months and not paid out yet.

    Args:
        employee: The employee.
        year: Year of the run being prepared.
        month: Its month.

    Returns:
        The reserve.
    """
    earlier = Payslip.objects.filter(employee=employee).filter(
        Q(run__year__lt=year) | Q(run__year=year, run__month__lt=month)
    )
    agg = earlier.aggregate(
        a=Coalesce(Sum("holiday_accrual"), ZERO), p=Coalesce(Sum("holiday_paid"), ZERO)
    )
    return agg["a"] - agg["p"]


def _earlier(employee: Employee, year: int, month: int) -> dict[str, Decimal]:
    """Figures from the employee's earlier payslips that the calculation needs.

    Args:
        employee: The employee.
        year: Year of the run being prepared.
        month: Its month.

    Returns:
        Keyword arguments for :func:`~ledgerax.payroll.calc.calculate`.
    """
    agg = Payslip.objects.filter(employee=employee, run__year=year, run__month__lt=month).aggregate(
        z=Coalesce(Sum("zvw_wage"), ZERO), s=Coalesce(Sum("sv_wage"), ZERO)
    )
    return {
        "holiday_reserved": holiday_reserved(employee, year, month),
        "ytd_zvw_wage": agg["z"],
        "ytd_sv_wage": agg["s"],
    }


def recalculate(slip: Payslip) -> Payslip:
    """Recalculate and save one payslip of a draft run.

    Args:
        slip: The payslip.

    Returns:
        The saved payslip.

    Raises:
        PostingError: If the run is booked.
    """
    run = slip.run
    if run.is_booked:
        raise PostingError("Undo the booking before changing a payslip.")
    profile = profile_for(run.company)
    calculate(slip, profile, holiday_reserved=holiday_reserved(slip.employee, run.year, run.month))
    slip.save()
    return slip


def prepare(company: Company, year: int, month: int) -> PayRun:
    """Create or refresh the draft pay run of a month.

    New employees get a payslip with their usual kilometres and
    working-from-home days; existing payslips keep what was typed in and are
    recalculated; employees no longer employed that month are dropped.

    Args:
        company: The employer.
        year: Year.
        month: Month.

    Returns:
        The draft run.

    Raises:
        PostingError: If the run is already booked.
    """
    profile = profile_for(company)
    with transaction.atomic():
        run, _ = PayRun.objects.get_or_create(
            company=company,
            year=year,
            month=month,
            defaults={
                "account_id": company.account_id,
                "pay_date": dt.date(
                    year, month, min(profile.pay_day, calendar.monthrange(year, month)[1])
                ),
            },
        )
        if run.is_booked:
            raise PostingError(f"{run} is booked; undo it first to change it.")
        employees = employees_in(company, year, month)
        run.payslips.exclude(employee__in=employees).delete()
        have = {s.employee_id: s for s in run.payslips.all()}
        for e in employees:
            slip = have.get(e.pk) or Payslip(
                account_id=company.account_id,
                run=run,
                employee=e,
                travel_km=e.travel_km,
                home_days=e.home_days,
            )
            slip.run, slip.employee = run, e
            calculate(slip, profile, **_earlier(e, year, month))
            slip.save()
    return run


@dataclass
class Totals:
    """Payslip amounts added up.

    Attributes:
        count: Number of payslips.
        amounts: Sum per field in :data:`SUM_FIELDS`.
    """

    count: int = 0
    amounts: dict[str, Decimal] = field(default_factory=lambda: dict.fromkeys(SUM_FIELDS, ZERO))

    def __getattr__(self, name: str) -> Decimal:
        """Read a sum as an attribute, e.g. ``totals.wage_tax``.

        Args:
            name: Field name.

        Returns:
            The sum.

        Raises:
            AttributeError: For unknown names.
        """
        amounts = self.__dict__.get("amounts", {})
        if name in amounts:
            return amounts[name]  # type: ignore[no-any-return]
        raise AttributeError(name)

    def add(self, slip: Payslip) -> None:
        """Add one payslip.

        Args:
            slip: The payslip.
        """
        self.count += 1
        for f in SUM_FIELDS:
            self.amounts[f] += getattr(slip, f)

    @property
    def premiums(self) -> Decimal:
        """Employer premiums: AWf, Aof, Whk and Zvw."""
        return self.awf + self.aof + self.whk + self.zvw

    @property
    def pension(self) -> Decimal:
        """Paid to the pension fund: employee plus employer contributions."""
        return self.pension_employee + self.pension_employer

    @property
    def to_pay(self) -> Decimal:
        """Total of the wage tax return: wage tax withheld plus employer premiums."""
        return self.wage_tax + self.premiums

    @property
    def gross(self) -> Decimal:
        """Salary, one-off pay, holiday allowance and taxed travel allowance paid."""
        return self.salary + self.bonus + self.holiday_paid + self.travel_taxed

    @property
    def tax_free(self) -> Decimal:
        """Tax-free allowances and WKR perks."""
        return self.travel_allowance + self.home_allowance + self.other_allowance + self.wkr_perks

    @property
    def employer_cost(self) -> Decimal:
        """Total cost to the employer."""
        return (
            self.salary
            + self.bonus
            + self.holiday_accrual
            + self.premiums
            + self.pension_employer
            + self.travel_taxed
            + self.tax_free
        )


def totals(slips: list[Payslip]) -> Totals:
    """Add up payslips.

    Args:
        slips: The payslips.

    Returns:
        The totals.
    """
    t = Totals()
    for s in slips:
        t.add(s)
    return t


def entry_lines(company: Company, t: Totals, label: str) -> list[Line]:
    """The ledger lines of a pay run (see the module docstring).

    Args:
        company: The employer.
        t: The run's totals.
        label: Text for the lines, e.g. "Payroll 03-2026".

    Returns:
        Balanced lines; zero lines are dropped when posting.
    """

    def acc(key: str):  # type: ignore[no-untyped-def]
        """Return the system account ``key``."""
        return system_account(company, key)

    return [
        Line(account=acc("salaries"), debit=t.salary + t.bonus, description=f"{label} salaries"),
        Line(account=acc("holiday_pay"), debit=t.holiday_accrual, description="Holiday allowance"),
        Line(account=acc("holiday_reserve"), credit=t.holiday_accrual),
        Line(account=acc("holiday_reserve"), debit=t.holiday_paid, description="Paid out"),
        Line(account=acc("social_charges"), debit=t.premiums, description="Employer premiums"),
        Line(account=acc("pension_costs"), debit=t.pension_employer),
        Line(account=acc("staff_allowances"), debit=t.tax_free, description="Tax-free allowances"),
        Line(
            account=acc("staff_allowances"),
            debit=t.travel_taxed,
            description="Travel allowance above the tax-free maximum",
        ),
        Line(
            account=acc("wage_tax"),
            credit=t.wage_tax + t.premiums,
            description=f"Wage tax return {label}",
        ),
        Line(account=acc("pension_payable"), credit=t.pension_employee + t.pension_employer),
        Line(
            account=acc("car_costs"), credit=t.car_contribution, description="Own car contribution"
        ),
        Line(account=acc("net_wages"), credit=t.net_pay, description=f"Net pay {label}"),
    ]


def check(run: PayRun) -> list[str]:
    """Reasons a pay run can't be booked yet, in plain words.

    Args:
        run: A draft run.

    Returns:
        An empty list when it may be booked.
    """
    reasons = []
    slips = list(run.payslips.all())
    if not slips:
        reasons.append("There are no payslips: add employees employed this month.")
    if any(s.net_pay < 0 for s in slips):
        reasons.append("A payslip has a negative net pay; check the figures.")
    earlier = PayRun.objects.filter(company=run.company, status=PayRun.Status.DRAFT).filter(
        Q(year__lt=run.year) | Q(year=run.year, month__lt=run.month)
    )
    if earlier.exists():
        reasons.append(f"Book {earlier.order_by('year', 'month').first()} first.")
    return reasons


def book(run: PayRun, user: User | None = None) -> PayRun:
    """Book a draft pay run and file its payslips with the employees.

    The payslips (and, for December or a last month of employment, the
    salary statement) are filed as PDFs in each employee's documents; see
    :func:`ledgerax.payroll.documents.after_booking`.

    Args:
        run: The run.
        user: Who books it.

    Returns:
        The booked run.

    Raises:
        PostingError: If it is booked, :func:`check` finds a problem, or the
            pay date is in a closed year.
    """
    if run.is_booked:
        raise PostingError(f"{run} is already booked.")
    reasons = check(run)
    if reasons:
        raise PostingError(" ".join(reasons))
    company = run.company
    label = f"{run.month:02d}-{run.year}"
    with transaction.atomic():
        t = totals(list(run.payslips.all()))
        run.entry = post_entry(
            company,
            run.pay_date,
            f"Payroll {label} ({t.count} payslips)",
            entry_lines(company, t, label),
            source=JournalEntry.Source.PAYROLL,
            reference=f"PAY{run.year}-{run.month:02d}",
            user=user,
        )
        run.status = PayRun.Status.BOOKED
        run.booked_at, run.booked_by = timezone.now(), user
        run.save(update_fields=["entry", "status", "booked_at", "booked_by"])
        audit.record("payroll.book", obj=run, summary=f"Booked {run}: net {t.net_pay}")
        from ledgerax.payroll.documents import after_booking

        after_booking(run, user)
    return run


def undo(run: PayRun, user: User | None = None) -> PayRun:
    """Reverse a booked pay run and make it a draft again.

    The payslip PDFs it filed are withdrawn (kept, but hidden), because the
    figures may change before it is booked again.

    Args:
        run: The booked run.
        user: Who undoes it.

    Returns:
        The draft run.

    Raises:
        PostingError: If it is not booked, a later run is booked, or the
            year is closed.
    """
    if not run.is_booked or run.entry is None:
        raise PostingError(f"{run} is not booked.")
    later = PayRun.objects.filter(company=run.company, status=PayRun.Status.BOOKED).filter(
        Q(year__gt=run.year) | Q(year=run.year, month__gt=run.month)
    )
    if later.exists():
        raise PostingError("Undo the later pay runs first.")
    with transaction.atomic():
        entry = run.entry
        run.entry, run.status = None, PayRun.Status.DRAFT
        run.booked_at, run.booked_by = None, None
        run.save(update_fields=["entry", "status", "booked_at", "booked_by"])
        reverse_entry(entry, user=user, description=f"Undo {run}")
        audit.record("payroll.undo", obj=run, summary=f"Undid {run}")
        from ledgerax.payroll.documents import after_undo

        after_undo(run)
    return run


# --- Yearly figures -----------------------------------------------------------


@dataclass
class YearStatement:
    """One employee's salary statement (jaaropgave) for a year.

    Attributes:
        employee: The employee.
        year: Calendar year.
        first: First day employed in the year.
        last: Last day employed in the year.
        totals: Booked payslips added up.
        tax_credit: The payroll tax credit was applied in the year.
        months: Number of booked payslips.
    """

    employee: Employee
    year: int
    first: dt.date
    last: dt.date
    totals: Totals
    tax_credit: bool
    months: int


def year_statement(employee: Employee, year: int) -> YearStatement:
    """Add up an employee's booked payslips of a year.

    Args:
        employee: The employee.
        year: Calendar year.

    Returns:
        The statement.
    """
    slips = list(
        Payslip.objects.filter(
            employee=employee, run__year=year, run__status=PayRun.Status.BOOKED
        ).select_related("run")
    )
    first = max(dt.date(year, 1, 1), employee.start_date)
    last = min(dt.date(year, 12, 31), employee.end_date or dt.date(year, 12, 31))
    return YearStatement(
        employee=employee,
        year=year,
        first=first,
        last=last,
        totals=totals(slips),
        tax_credit=any(s.tax_credit for s in slips),
        months=len(slips),
    )


@dataclass
class WkrOverview:
    """The work-related costs scheme of a year.

    Attributes:
        year: Calendar year.
        wage_bill: Taxable wages of all booked payslips (the fiscal wage bill).
        free_space: Tax-free budget.
        payslip_perks: WKR perks paid through payslips.
        employee_perks: Free-space perks logged per employee (outside payslips).
        other_costs: WKR costs entered by hand.
        used: Total WKR costs.
        excess: Costs above the free space.
        levy: Final levy due on the excess, filed with the return of
            February of the next year.
        rates_known: False when the year's figures are not in Ledgerax yet.
    """

    year: int
    wage_bill: Decimal
    free_space: Decimal
    payslip_perks: Decimal
    employee_perks: Decimal
    other_costs: Decimal
    used: Decimal
    excess: Decimal
    levy: Decimal
    rates_known: bool


def wkr_year(company: Company, year: int) -> WkrYear:
    """The company's WKR record of a year, created on first use.

    Args:
        company: The employer.
        year: Calendar year.

    Returns:
        The record.
    """
    with system_setup():
        row, _ = WkrYear.objects.get_or_create(
            company=company, year=year, defaults={"account_id": company.account_id}
        )
    return row


def wkr_overview(company: Company, year: int) -> WkrOverview:
    """Work out the WKR free space, what was used and the final levy.

    Args:
        company: The employer.
        year: Calendar year.

    Returns:
        The overview.
    """
    rates, known = rates_for(year)
    agg = Payslip.objects.filter(
        run__company=company, run__year=year, run__status=PayRun.Status.BOOKED
    ).aggregate(w=Coalesce(Sum("taxable_wage"), ZERO), p=Coalesce(Sum("wkr_perks"), ZERO))
    bill = agg["w"]
    free = money(
        min(bill, rates.wkr_threshold) * rates.wkr_low / 100
        + max(ZERO, bill - rates.wkr_threshold) * rates.wkr_high / 100
    )
    other = wkr_year(company, year).other_costs
    logged = WkrBenefit.objects.filter(
        employee__company=company, date__year=year, kind=WkrBenefit.Kind.FREE_SPACE
    ).aggregate(t=Coalesce(Sum("amount"), ZERO))["t"]
    used = agg["p"] + logged + other
    excess = max(ZERO, used - free)
    return WkrOverview(
        year=year,
        wage_bill=bill,
        free_space=free,
        payslip_perks=agg["p"],
        employee_perks=logged,
        other_costs=other,
        used=used,
        excess=excess,
        levy=money(excess * rates.wkr_levy / 100),
        rates_known=known,
    )
