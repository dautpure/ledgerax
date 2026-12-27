"""Payroll screens: settings, employees, pay runs, payslips, wage tax figures, jaaropgave, WKR, DGA.

Salaries are personal, so every payroll screen is open only to owners,
accountants and customer admins (see :func:`payroll_view`).
"""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ledgerax.attachments import services as attachment_services
from ledgerax.books.posting import PostingError
from ledgerax.core import audit
from ledgerax.corporate.models import Shareholder
from ledgerax.payroll import dga, doc_types, employee_card, services
from ledgerax.payroll import documents as employee_files
from ledgerax.payroll.forms import (
    EmployeeForm,
    PayrollProfileForm,
    PayRunForm,
    PayslipForm,
    SalaryCheckForm,
    WkrBenefitForm,
    WkrYearForm,
    iban_is_valid,
)
from ledgerax.payroll.models import Employee, ManagementAgreement, PayRun, Payslip, WkrBenefit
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


@payroll_view("payroll-settings")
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
    return shell(
        request, "payroll/settings.html", {"form": form, "rates": rates}, "payroll-settings"
    )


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
    missing = employee_files.missing_counts(staff)
    counts = attachment_services.attachment_counts(staff)
    for e in staff:
        e.yearly = dga.yearly_salary(e)  # type: ignore[attr-defined]
        e.missing_docs = missing.get(e.pk, [])  # type: ignore[attr-defined]
        e.n_docs = counts.get(e.pk, 0)  # type: ignore[attr-defined]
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
            attachment_services.extend_retention(employee)
            messages.success(request, f"{employee.name} saved.")
            return redirect("payroll:employee", employee.pk)
    rates, _ = rates_for(dt.date.today().year)
    km_rate = services.profile_for(company).km_rate
    iban = employee.iban if employee.pk else ""
    context = {
        "form": form,
        "employee": employee,
        "rates": rates,
        "km_rate": km_rate,
        "tab": "details",
        "iban_ok": bool(iban) and iban_is_valid(iban),
        "allowance_month": (
            employee.travel_km * km_rate + employee.home_days * rates.home_allowance
        ),
    }
    if employee.pk:
        context.update(_employee_header(request, employee, "details"))
    return shell(request, "payroll/employee_form.html", context, "employees")


def _employee_header(request: HttpRequest, employee: Employee, tab: str) -> dict[str, Any]:
    """Context for the header, summary strip and tabs shared by every employee tab.

    Args:
        request: The current request.
        employee: A saved employee.
        tab: The open tab.

    Returns:
        Template context.
    """
    year = dt.date.today().year
    files = attachment_services.for_record(employee)
    wkr = employee_card.wkr_employee(employee, year)
    return {
        "employee": employee,
        "tab": tab,
        "facts": employee_files.status_facts(employee),
        "latest": employee_card.latest_payslip(employee),
        "agreement_file": employee_card.signed_agreement(employee),
        "this_year": year,
        "counts": {
            "payslips": Payslip.objects.filter(employee=employee, run__year=year).count(),
            "statements": len(employee_card.statement_years(employee)),
            "wkr": wkr.total,
            "documents": files.filter(generated=False).count(),
        },
    }


def _tab_year(request: HttpRequest, employee: Employee) -> int:
    """The year picked on a tab, limited to the years the person was employed.

    Args:
        request: GET with an optional ``?year=``.
        employee: The employee.

    Returns:
        The year.
    """
    years = employee_card.years_employed(employee)
    year = _year(request)
    return year if year in years else years[0]


@payroll_view("employees")
def employee_payslips(request: HttpRequest, pk: int) -> HttpResponse:
    """The employee's Payslips tab: year-to-date totals and one row per month.

    Args:
        request: GET with an optional ``?year=``.
        pk: Employee id.

    Returns:
        The page.
    """
    employee = _employee(request, pk)
    year = _tab_year(request, employee)
    context = {
        **_employee_header(request, employee, "payslips"),
        "year": year,
        "years": employee_card.years_employed(employee),
        "p": employee_card.payslip_year(employee, year),
        "profile": services.profile_for(employee.company),
    }
    return shell(request, "payroll/employee_payslips.html", context, "employees")


@payroll_view("employees")
def employee_payslips_zip(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """Download every filed payslip PDF of a year as one ZIP file.

    Args:
        request: GET.
        pk: Employee id.
        year: Calendar year.

    Returns:
        The ZIP file.
    """
    employee = _employee(request, pk)
    p = employee_card.payslip_year(employee, year)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for row in p.rows:
            if row.pdf is not None:
                with row.pdf.file.open("rb") as fh:
                    zf.writestr(row.pdf.name, fh.read())
    response = HttpResponse(buf.getvalue(), content_type="application/zip")
    name = f"payslips-{year}-{employee.number}.zip"
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["Cache-Control"] = "private, no-store"
    audit.record("payroll.payslips_zip", obj=employee, summary=f"Downloaded payslips {year}")
    return response


@payroll_view("employees")
def employee_jaaropgaven(request: HttpRequest, pk: int) -> HttpResponse:
    """The employee's Jaaropgaven tab: one card per year and the list of statements.

    Args:
        request: GET.
        pk: Employee id.

    Returns:
        The page.
    """
    employee = _employee(request, pk)
    context = {
        **_employee_header(request, employee, "jaaropgaven"),
        "statements": employee_card.statement_years(employee),
    }
    return shell(request, "payroll/employee_jaaropgaven.html", context, "employees")


@payroll_view("employees")
@require_POST
def employee_jaaropgave_file(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """Save one employee's salary statement of a year as a PDF in their documents.

    Args:
        request: POST.
        pk: Employee id.
        year: Calendar year.

    Returns:
        A redirect to the Jaaropgaven tab.
    """
    employee = _employee(request, pk)
    if employee_files.file_jaaropgave(employee, year, request.user) is None:  # type: ignore[arg-type]
        messages.info(request, f"The {year} statement in the documents is already up to date.")
    else:
        messages.success(request, f"Salary statement {year} saved in the documents.")
    return redirect("payroll:employee_jaaropgaven", pk)


@payroll_view("employees")
def employee_wkr(request: HttpRequest, pk: int) -> HttpResponse:
    """The employee's WKR tab: perks given outside the payslip and the company budget.

    Args:
        request: GET with an optional ``?year=``, or POST with a new perk.
        pk: Employee id.

    Returns:
        The page, or a redirect after saving.
    """
    employee = _employee(request, pk)
    year = _tab_year(request, employee)
    benefit = WkrBenefit(
        account_id=employee.account_id,
        employee=employee,
        date=dt.date.today() if year == dt.date.today().year else dt.date(year, 12, 31),
    )
    form = WkrBenefitForm(request.POST or None, instance=benefit)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"{benefit.description} logged for {employee.name}.")
        url = reverse("payroll:employee_wkr", args=[pk])
        return redirect(f"{url}?year={benefit.date.year}")
    rates, _ = rates_for(year)
    context = {
        **_employee_header(request, employee, "wkr"),
        "year": year,
        "years": employee_card.years_employed(employee),
        "w": employee_card.wkr_employee(employee, year),
        "form": form,
        "rates": rates,
        "show_form": request.method == "POST",
    }
    return shell(request, "payroll/employee_wkr.html", context, "employees")


@payroll_view("employees")
@require_POST
def employee_wkr_remove(request: HttpRequest, pk: int, benefit: int) -> HttpResponse:
    """Delete a logged WKR perk.

    Args:
        request: POST.
        pk: Employee id.
        benefit: The perk's id.

    Returns:
        A redirect to the WKR tab.
    """
    employee = _employee(request, pk)
    row = get_object_or_404(WkrBenefit, pk=benefit, employee=employee)
    year = row.date.year
    row.delete()
    messages.success(request, f"{row.description} removed.")
    return redirect(f"{reverse('payroll:employee_wkr', args=[pk])}?year={year}")


@payroll_view("employees")
def employee_documents(request: HttpRequest, pk: int) -> HttpResponse:
    """The employee's Documents tab: signed documents and HR files, with comments.

    Args:
        request: GET, or POST with ``files``, ``category`` and an optional ``note``.
        pk: Employee id.

    Returns:
        The page, or a redirect after uploading.
    """
    employee = _employee(request, pk)
    writable = can_write(request)
    if request.method == "POST":
        if not writable:
            raise PermissionDenied("Read-only")
        category = request.POST.get("category", "")
        files = request.FILES.getlist("files")
        if category not in dict(doc_types.UPLOAD_CHOICES):
            messages.error(request, "Pick what kind of document it is.")
        elif not files:
            messages.error(request, "Choose a file to upload.")
        else:
            try:
                added = attachment_services.add(
                    employee,
                    files,
                    request.user,
                    request.POST.get("note", ""),
                    tags=request.POST.get("tags", ""),
                    category=category,
                )
            except ValidationError as exc:
                for msg in exc.messages:
                    messages.error(request, msg)
            else:
                names = ", ".join(a.name for a in added)
                messages.success(request, f"Saved in {employee.name}'s documents: {names}.")
        return redirect("payroll:employee_documents", pk)
    context = {
        **_employee_header(request, employee, "documents"),
        "docs": employee_card.document_rows(employee, can_write=writable),
        "missing": employee_card.missing_types(employee),
        "upload_choices": doc_types.UPLOAD_CHOICES,
        "preselect": request.GET.get("type", ""),
        "accept": attachment_services.ACCEPT,
        "max_mb": attachment_services.MAX_BYTES // (1024 * 1024),
    }
    return shell(request, "payroll/employee_documents.html", context, "employees")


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


@payroll_view("payslips")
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


@payroll_view("payslips")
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


@payroll_view("jaaropgave")
def jaaropgaven(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """The year's salary statements (jaaropgaven), one row per employee.

    Args:
        request: GET.
        year: Calendar year; without it the current year (last year in January).

    Returns:
        The page.
    """
    year = year or _default_year(statements=True)
    company = request.company  # type: ignore[attr-defined]
    first, last = dt.date(year, 1, 1), dt.date(year, 12, 31)
    statements = [
        services.year_statement(e, year)
        for e in Employee.objects.filter(company=company)
        if e.employed_in(first, last)
    ]
    open_runs = PayRun.objects.filter(company=company, year=year, status=PayRun.Status.DRAFT)
    context = {
        "year": year,
        "statements": statements,
        "open_runs": open_runs,
        "can_write": can_write(request),
    }
    return shell(request, "payroll/jaaropgaven.html", context, "jaaropgave")


@payroll_view("jaaropgave")
@require_POST
def jaaropgaven_file(request: HttpRequest, year: int) -> HttpResponse:
    """Save every salary statement of a year as a PDF in the employees' documents.

    Ledgerax does this by itself when December is booked; this button is for
    a statement needed earlier, or after a correction.

    Args:
        request: POST.
        year: Calendar year.

    Returns:
        A redirect to the statements.
    """
    if not can_write(request):
        raise PermissionDenied("Read-only")
    company = request.company  # type: ignore[attr-defined]
    first, last = dt.date(year, 1, 1), dt.date(year, 12, 31)
    filed = 0
    for e in Employee.objects.filter(company=company):
        if e.employed_in(first, last):
            filed += employee_files.file_jaaropgave(e, year, request.user) is not None  # type: ignore[arg-type]
    if filed:
        messages.success(request, f"{filed} salary statement(s) saved in the employees' documents.")
    else:
        messages.info(request, "Nothing new to save: the documents already hold these statements.")
    return redirect("payroll:jaaropgaven", year)


def _default_year(*, statements: bool = False) -> int:
    """The year a year-less payroll link opens.

    Args:
        statements: For salary statements, which are made in January for
            the year before.

    Returns:
        The year.
    """
    today = dt.date.today()
    return today.year - 1 if statements and today.month == 1 else today.year


@payroll_view("payslips")
def payslip_list(request: HttpRequest) -> HttpResponse:
    """Every payslip and wage tax return of a year: one row per month, one column per employee.

    Args:
        request: GET with an optional ``?year=``.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    year = _year(request)
    runs = {
        r.month: r
        for r in PayRun.objects.filter(company=company, year=year).prefetch_related(
            "payslips__employee"
        )
    }
    staff = [
        e
        for e in Employee.objects.filter(company=company)
        if e.employed_in(dt.date(year, 1, 1), dt.date(year, 12, 31))
    ]
    rows = []
    for month in range(1, 13):
        run = runs.get(month)
        slips = {s.employee_id: s for s in run.payslips.all()} if run else {}
        rows.append(
            {
                "month": month,
                "name": MONTHS[month - 1],
                "run": run,
                "cells": [slips.get(e.pk) for e in staff],
                "totals": services.totals(list(slips.values())) if slips else None,
                "due": services.return_due_date(year, month),
            }
        )
    context = {"year": year, "rows": rows, "staff": staff}
    return shell(request, "payroll/payslip_list.html", context, "payslips")


@payroll_view("jaaropgave")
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


@payroll_view("wkr")
def wkr(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """The work-related costs scheme (WKR) of a year.

    Args:
        request: GET, or POST with the other costs.
        year: Calendar year; the current year without it.

    Returns:
        The page, or a redirect after saving.
    """
    year = year or _default_year()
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
    return shell(request, "payroll/wkr.html", context, "wkr")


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


@payroll_view("salary-check")
def salary_checks(request: HttpRequest, year: int | None = None) -> HttpResponse:
    """The customary salary check of every DGA on the payroll.

    Args:
        request: GET.
        year: Calendar year; the current year without it.

    Returns:
        The page.
    """
    year = year or _default_year()
    company = request.company  # type: ignore[attr-defined]
    outcomes = [
        dga.evaluate(dga.check_for(e, year))
        for e in Employee.objects.filter(company=company, is_dga=True)
    ]
    context = {"year": year, "outcomes": outcomes, "norm": rates_for(year)[0].customary_salary}
    return shell(request, "payroll/salary_checks.html", context, "salary-check")


@payroll_view("salary-check")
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
    return shell(request, "payroll/salary_check.html", context, "salary-check")


@payroll_view("salary-check")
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


@payroll_view("salary-check")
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


@payroll_view("payroll-documents")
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
    return shell(request, "payroll/documents.html", context, "payroll-documents")
