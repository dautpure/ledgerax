"""Payroll screens: settings, employees, pay runs, payslips, wage tax figures, jaaropgave, WKR, DGA.

Salaries are personal, so every payroll screen is open only to owners,
accountants and customer admins (see :func:`payroll_view`).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ledgerax.books.posting import PostingError
from ledgerax.corporate.models import Shareholder
from ledgerax.payroll import dga, services
from ledgerax.payroll.forms import (
    EmployeeForm,
    PayrollProfileForm,
    PayRunForm,
    PayslipForm,
    SalaryCheckForm,
    WkrYearForm,
)
from ledgerax.payroll.models import Employee, ManagementAgreement, PayRun, Payslip
from ledgerax.payroll.rates import rates_for
from ledgerax.tenancy.models import Company
from ledgerax.web.access import can_write, company_view, shell

MONTHS = [dt.date(2000, m, 1).strftime("%B") for m in range(1, 13)]


def may_see_payroll(request: HttpRequest) -> bool:
    """Whether the user may see salaries in the active company.

    Args:
        request: The current request.

    Returns:
        True for owners, accountants and customer admins.
    """
    tenant = getattr(request, "tenant", None)
    return bool(tenant and tenant.sees_payroll)


def payroll_view(
    active: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Decorate a payroll view: :func:`company_view` plus the payroll role check.

    Args:
        active: Sidebar slug to highlight.

    Returns:
        The decorator.
    """

    def decorator(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        """Wrap ``view``."""

        @wraps(view)
        def checked(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            """Refuse users who may not see salaries, then run the view.

            Raises:
                PermissionDenied: For members and read-only users.
            """
            if not may_see_payroll(request):
                raise PermissionDenied("Payroll is open to owners, accountants and admins.")
            return view(request, *args, **kwargs)

        return company_view(active)(checked)

    return decorator


def _year(request: HttpRequest) -> int:
    """The year in ``?year=``, or the current year.

    Args:
        request: The current request.

    Returns:
        The year.
    """
    try:
        return int(request.GET.get("year", ""))
    except ValueError:
        return dt.date.today().year


def _run(request: HttpRequest, year: int, month: int) -> PayRun:
    """Load a pay run of the active company.

    Args:
        request: The current request.
        year: Year.
        month: Month.

    Returns:
        The run.
    """
    return get_object_or_404(
        PayRun,
        company=request.company,  # type: ignore[attr-defined]
        year=year,
        month=month,
    )


def _employee(request: HttpRequest, pk: int) -> Employee:
    """Load an employee of the active company.

    Args:
        request: The current request.
        pk: Employee id.

    Returns:
        The employee.
    """
    return get_object_or_404(Employee, pk=pk, company=request.company)  # type: ignore[attr-defined]


def _group(company: Company) -> list[Company]:
    """The other companies in the company's group (for "works for").

    Args:
        company: The employer.

    Returns:
        Group companies except the employer.
    """
    return [c for c in dga.group_companies(company) if c.pk != company.pk]


# --- Overview and settings ----------------------------------------------------


@payroll_view("payroll")
def index(request: HttpRequest) -> HttpResponse:
    """The payroll year: a row per month with its run, and the yearly items.

    Args:
        request: GET with an optional ``?year=``.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    year = _year(request)
    runs = {r.month: r for r in PayRun.objects.filter(company=company, year=year)}
    rows = []
    for month in range(1, 13):
        run = runs.get(month)
        slips = list(run.payslips.all()) if run else []
        rows.append(
            {
                "month": month,
                "name": MONTHS[month - 1],
                "run": run,
                "totals": services.totals(slips) if run else None,
                "due": services.return_due_date(year, month),
                "staff": len(services.employees_in(company, year, month)),
            }
        )
    _, known = rates_for(year)
    context = {
        "year": year,
        "rows": rows,
        "profile": services.profile_for(company),
        "employees": Employee.objects.filter(company=company),
        "dgas": Employee.objects.filter(company=company, is_dga=True),
        "wkr": services.wkr_overview(company, year),
        "rates_known": known,
        "today": dt.date.today(),
    }
    return shell(request, "payroll/index.html", context, "payroll")


@payroll_view("payroll")
def settings_view(request: HttpRequest) -> HttpResponse:
    """The employer's payroll settings.

    Args:
        request: GET, or POST with the settings.

    Returns:
        The form, or a redirect after saving.
    """
    profile = services.profile_for(request.company)  # type: ignore[attr-defined]
    form = PayrollProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Payroll settings saved.")
        return redirect("payroll:index")
    rates, _ = rates_for(dt.date.today().year)
    return shell(request, "payroll/settings.html", {"form": form, "rates": rates}, "payroll")


# --- Employees ----------------------------------------------------------------


@payroll_view("employees")
def employees(request: HttpRequest) -> HttpResponse:
    """The employer's employees.

    Args:
        request: GET.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    staff = list(Employee.objects.filter(company=company).select_related("works_at"))
    for e in staff:
        e.yearly = dga.yearly_salary(e)  # type: ignore[attr-defined]
    seconded = Employee.objects.filter(works_at=company).select_related("company")
    context = {"staff": staff, "seconded": seconded, "today": dt.date.today()}
    return shell(request, "payroll/employees.html", context, "employees")


@payroll_view("employees")
def employee_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Add or change an employee.

    Args:
        request: GET, or POST with the employee.
        pk: Employee id when editing.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    if pk:
        employee = _employee(request, pk)
    else:
        count = Employee.objects.filter(company=company).count()
        employee = Employee(
            account_id=company.account_id,
            company=company,
            number=f"{count + 1:03d}",
            start_date=dt.date.today().replace(day=1),
        )
    form = EmployeeForm(request.POST or None, instance=employee, group=_group(company))
    if request.method == "POST":
        if "delete" in request.POST and employee.pk:
            if employee.payslips.exists():
                messages.error(request, "This employee has payslips; set an end date instead.")
                return redirect("payroll:employee", employee.pk)
            employee.delete()
            messages.success(request, f"{employee.name} removed.")
            return redirect("payroll:employees")
        if form.is_valid():
            form.save()
            messages.success(request, f"{employee.name} saved.")
            return redirect("payroll:employees")
    rates, _ = rates_for(dt.date.today().year)
    context = {"form": form, "employee": employee, "rates": rates}
    return shell(request, "payroll/employee_form.html", context, "employees")


# --- Pay runs -----------------------------------------------------------------


@payroll_view("payroll")
@require_POST
def run_prepare(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """Create or refresh the draft pay run of a month.

    Args:
        request: POST.
        year: Year.
        month: Month.

    Returns:
        A redirect to the run.
    """
    if not 1 <= month <= 12:
        raise PermissionDenied("Unknown month.")
    try:
        run = services.prepare(request.company, year, month)  # type: ignore[attr-defined]
    except PostingError as exc:
        messages.error(request, str(exc))
        return redirect("payroll:index")
    messages.success(request, f"{run} prepared: {run.payslips.count()} payslips calculated.")
    return redirect("payroll:run", year, month)


@payroll_view("payroll")
def run_detail(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """A pay run: the payslips, totals, checks and booking.

    Args:
        request: GET, or POST with the pay date and notes.
        year: Year.
        month: Month.

    Returns:
        The page.
    """
    run = _run(request, year, month)
    form = PayRunForm(request.POST or None, instance=run)
    if request.method == "POST":
        if run.is_booked:
            messages.error(request, "Undo the booking before changing the run.")
        elif form.is_valid():
            form.save()
            messages.success(request, "Saved.")
        return redirect("payroll:run", year, month)
    slips = list(run.payslips.select_related("employee"))
    t = services.totals(slips)
    _, known = rates_for(year)
    context = {
        "run": run,
        "form": form,
        "slips": slips,
        "t": t,
        "problems": [] if run.is_booked else services.check(run),
        "due": services.return_due_date(year, month),
        "rates_known": known,
        "month_name": MONTHS[month - 1],
    }
    return shell(request, "payroll/run.html", context, "payroll")


@payroll_view("payroll")
@require_POST
def run_book(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """Book a draft pay run.

    Args:
        request: POST.
        year: Year.
        month: Month.

    Returns:
        A redirect to the run.
    """
    run = _run(request, year, month)
    try:
        services.book(run, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{run} booked.")
    return redirect("payroll:run", year, month)


@payroll_view("payroll")
@require_POST
def run_undo(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """Reverse a booked pay run.

    Args:
        request: POST.
        year: Year.
        month: Month.

    Returns:
        A redirect to the run.
    """
    run = _run(request, year, month)
    try:
        services.undo(run, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{run} is a draft again.")
    return redirect("payroll:run", year, month)


@payroll_view("payroll")
@require_POST
def run_delete(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """Delete a draft pay run.

    Args:
        request: POST.
        year: Year.
        month: Month.

    Returns:
        A redirect to the payroll year.
    """
    run = _run(request, year, month)
    if run.is_booked:
        messages.error(request, "Undo the booking first.")
        return redirect("payroll:run", year, month)
    run.delete()
    messages.success(request, f"Draft {run} deleted.")
    return redirect(f"{reverse('payroll:index')}?year={year}")


@payroll_view("payroll")
def payslip_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change a payslip's inputs or type over calculated figures, then recalculate.

    Args:
        request: GET, or POST with the payslip.
        pk: Payslip id.

    Returns:
        The form, or a redirect to the run.
    """
    slip = get_object_or_404(
        Payslip.objects.select_related("run", "employee"),
        pk=pk,
        run__company=request.company,  # type: ignore[attr-defined]
    )
    run = slip.run
    form = PayslipForm(request.POST or None, instance=slip)
    if request.method == "POST":
        if run.is_booked:
            messages.error(request, "Undo the booking before changing a payslip.")
            return redirect("payroll:run", run.year, run.month)
        if form.is_valid():
            with transaction.atomic():
                form.save(commit=False)
                services.recalculate(slip)
            messages.success(request, f"Payslip of {slip.employee.name} recalculated.")
            return redirect("payroll:run", run.year, run.month)
    context = {"form": form, "slip": slip, "run": run}
    return shell(request, "payroll/payslip_form.html", context, "payroll")


# --- Documents ----------------------------------------------------------------


def _employer_context(company: Company) -> dict[str, Any]:
    """Employer details printed on payroll documents.

    Args:
        company: The employer.

    Returns:
        Template context.
    """
    return {"company": company, "profile": services.profile_for(company)}


@payroll_view("payroll")
def payslips_print(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """Printable payslips of a run, one per page, or one payslip with ``?slip=``.

    Args:
        request: GET.
        year: Year.
        month: Month.

    Returns:
        The printable page.
    """
    run = _run(request, year, month)
    slips = run.payslips.select_related("employee")
    if request.GET.get("slip"):
        slips = slips.filter(pk=request.GET["slip"])
    context = {
        **_employer_context(run.company),
        "run": run,
        "slips": list(slips),
        "month_name": MONTHS[month - 1],
    }
    return render(request, "payroll/payslips_print.html", context)


@payroll_view("payroll")
def wage_return(request: HttpRequest, year: int, month: int) -> HttpResponse:
    """The month's wage tax return figures, ready to copy (Ledgerax never files it).

    Args:
        request: GET.
        year: Year.
        month: Month.

    Returns:
        The printable page.
    """
    run = _run(request, year, month)
    slips = list(run.payslips.select_related("employee"))
    context = {
        **_employer_context(run.company),
        "run": run,
        "slips": slips,
        "t": services.totals(slips),
        "due": services.return_due_date(year, month),
        "month_name": MONTHS[month - 1],
    }
    return render(request, "payroll/wage_return_print.html", context)


@payroll_view("payroll")
def jaaropgaven(request: HttpRequest, year: int) -> HttpResponse:
    """The year's salary statements (jaaropgaven), one row per employee.

    Args:
        request: GET.
        year: Calendar year.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    first, last = dt.date(year, 1, 1), dt.date(year, 12, 31)
    statements = [
        services.year_statement(e, year)
        for e in Employee.objects.filter(company=company)
        if e.employed_in(first, last)
    ]
    open_runs = PayRun.objects.filter(company=company, year=year, status=PayRun.Status.DRAFT)
    context = {"year": year, "statements": statements, "open_runs": open_runs}
    return shell(request, "payroll/jaaropgaven.html", context, "payroll")


@payroll_view("payroll")
def jaaropgave_print(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """One employee's printable salary statement.

    Args:
        request: GET.
        pk: Employee id.
        year: Calendar year.

    Returns:
        The printable page.
    """
    employee = _employee(request, pk)
    context = {
        **_employer_context(employee.company),
        "s": services.year_statement(employee, year),
        "year": year,
    }
    return render(request, "payroll/jaaropgave_print.html", context)


@payroll_view("payroll")
def wkr(request: HttpRequest, year: int) -> HttpResponse:
    """The work-related costs scheme (WKR) of a year.

    Args:
        request: GET, or POST with the other costs.
        year: Calendar year.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    row = services.wkr_year(company, year)
    form = WkrYearForm(request.POST or None, instance=row)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("payroll:wkr", year)
    rates, _ = rates_for(year)
    context = {
        "year": year,
        "form": form,
        "o": services.wkr_overview(company, year),
        "rates": rates,
    }
    return shell(request, "payroll/wkr.html", context, "payroll")


@payroll_view("employees")
def employment_agreement(request: HttpRequest, pk: int) -> HttpResponse:
    """Printable employment agreement, or director agreement for a director.

    Args:
        request: GET.
        pk: Employee id.

    Returns:
        The printable page.
    """
    employee = _employee(request, pk)
    year = employee.start_date.year
    rates, _ = rates_for(year)
    agreement = ManagementAgreement.objects.filter(
        company=employee.company, director=employee
    ).first()
    context = {
        **_employer_context(employee.company),
        "e": employee,
        "yearly": dga.yearly_salary(employee),
        "holidays": employee.hours_per_week * 4,
        "agreement": agreement,
        "rates": rates,
    }
    return render(request, "payroll/employment_agreement_print.html", context)


# --- DGA customary salary -----------------------------------------------------


@payroll_view("payroll")
def salary_checks(request: HttpRequest, year: int) -> HttpResponse:
    """The customary salary check of every DGA on the payroll.

    Args:
        request: GET.
        year: Calendar year.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    outcomes = [
        dga.evaluate(dga.check_for(e, year))
        for e in Employee.objects.filter(company=company, is_dga=True)
    ]
    context = {"year": year, "outcomes": outcomes, "norm": rates_for(year)[0].customary_salary}
    return shell(request, "payroll/salary_checks.html", context, "payroll")


@payroll_view("payroll")
def salary_check(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """One DGA's customary salary check: inputs, outcome and the documents.

    Args:
        request: GET, or POST with the inputs.
        pk: Employee id.
        year: Calendar year.

    Returns:
        The page, or a redirect after saving.
    """
    employee = _employee(request, pk)
    check = dga.check_for(employee, year)
    form = SalaryCheckForm(request.POST or None, instance=check)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Saved.")
        return redirect("payroll:salary_check", year=year, pk=pk)
    context = {"form": form, "o": dga.evaluate(check), "e": employee, "year": year}
    return shell(request, "payroll/salary_check.html", context, "payroll")


@payroll_view("payroll")
def salary_check_print(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """Printable substantiation of the DGA's salary (onderbouwing gebruikelijk loon).

    Args:
        request: GET.
        pk: Employee id.
        year: Calendar year.

    Returns:
        The printable page.
    """
    employee = _employee(request, pk)
    o = dga.evaluate(dga.check_for(employee, year))
    agreement = ManagementAgreement.objects.filter(
        company=employee.company, director=employee
    ).first()
    context = {
        **_employer_context(employee.company),
        "o": o,
        "e": employee,
        "year": year,
        "agreement": agreement,
    }
    return render(request, "payroll/salary_check_print.html", context)


@payroll_view("payroll")
def salary_resolution(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """Printable shareholders' resolution setting the director's salary for a year.

    Args:
        request: GET.
        pk: Employee id.
        year: Calendar year.

    Returns:
        The printable page.
    """
    employee = _employee(request, pk)
    check = dga.check_for(employee, year)
    context = {
        **_employer_context(employee.company),
        "e": employee,
        "year": year,
        "o": dga.evaluate(check),
        "date": check.resolution_date or dt.date(year, 1, 1),
        "shareholders": list(Shareholder.objects.filter(company=employee.company)),
    }
    return render(request, "payroll/salary_resolution_print.html", context)


@payroll_view("payroll")
def documents(request: HttpRequest) -> HttpResponse:
    """Every payroll and management fee document of a year in one list.

    Args:
        request: GET with an optional ``?year=``.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    year = _year(request)
    context = {
        "year": year,
        "employees": Employee.objects.filter(company=company),
        "runs": PayRun.objects.filter(company=company, year=year).order_by("month"),
        "agreements": ManagementAgreement.objects.filter(
            Q(company=company) | Q(client=company)
        ).select_related("company", "client"),
        "can_write": can_write(request),
    }
    return shell(request, "payroll/documents.html", context, "payroll")
