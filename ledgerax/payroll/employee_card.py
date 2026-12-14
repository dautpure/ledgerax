"""Figures for the tabs of an employee's page: payslips, jaaropgaven, WKR and documents.

The employee page has a header (status, latest payslip, signed agreement and
a strip with salary, pension, car, 30% ruling and AOW), then five tabs. Each
tab's figures are put together here so the views stay thin.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.db.models import Sum
from django.db.models.functions import Coalesce

from ledgerax.attachments import services as attachments
from ledgerax.attachments.models import Attachment
from ledgerax.payroll import doc_types
from ledgerax.payroll.models import Employee, PayRun, Payslip, WkrBenefit

ZERO = Decimal("0.00")
MONTHS = [dt.date(2000, m, 1).strftime("%B") for m in range(1, 13)]


def _filed(employee: Employee, category: str) -> dict[str, Attachment]:
    """The employee's generated files of one type, by what they were made from.

    Args:
        employee: The employee.
        category: ``payslip`` or ``jaaropgave``.

    Returns:
        Reference (e.g. ``payslip:42``) -> file.
    """
    files = attachments.for_record(employee).filter(generated=True, category=category)
    return {a.reference: a for a in files}


def latest_payslip(employee: Employee) -> Payslip | None:
    """The employee's most recent booked payslip.

    Args:
        employee: The employee.

    Returns:
        The payslip, or None.
    """
    return (
        Payslip.objects.filter(employee=employee, run__status=PayRun.Status.BOOKED)
        .select_related("run")
        .order_by("-run__year", "-run__month")
        .first()
    )


def signed_agreement(employee: Employee) -> Attachment | None:
    """The most recently uploaded signed employment or director agreement.

    Args:
        employee: The employee.

    Returns:
        The file, or None.
    """
    return attachments.for_record(employee).filter(category=doc_types.CONTRACT).first()


def years_employed(employee: Employee, today: dt.date | None = None) -> list[int]:
    """Calendar years the employee was employed, newest first.

    Args:
        employee: The employee.
        today: Reference date (for tests).

    Returns:
        The years, up to this year.
    """
    today = today or dt.date.today()
    last = min(today.year, employee.end_date.year) if employee.end_date else today.year
    return list(range(last, employee.start_date.year - 1, -1))


@dataclass
class PayslipRow:
    """One month on the Payslips tab.

    Attributes:
        slip: The payslip.
        name: E.g. "May 2026".
        gross: Salary, bonus and holiday allowance paid.
        deductions: Wage tax, employee pension and own car contribution.
        tax_free: Tax-free reimbursements and WKR perks paid.
        pdf: The PDF filed in the employee's documents, once booked.
    """

    slip: Payslip
    name: str
    gross: Decimal
    deductions: Decimal
    tax_free: Decimal
    pdf: Attachment | None


@dataclass
class PayslipYear:
    """The Payslips tab of one year.

    Attributes:
        year: Calendar year.
        rows: One per month with a payslip.
        gross: Gross pay of the booked months.
        holiday_paid: Holiday allowance among it.
        net: Net pay of the booked months.
        tax_free: Tax-free part of the net pay.
        booked: Booked months.
        drafts: Months still in draft.
        pdfs: Number of filed payslip PDFs (for the ZIP download).
    """

    year: int
    rows: list[PayslipRow] = field(default_factory=list)
    gross: Decimal = ZERO
    holiday_paid: Decimal = ZERO
    net: Decimal = ZERO
    tax_free: Decimal = ZERO
    booked: int = 0
    drafts: int = 0
    pdfs: int = 0


def payslip_year(employee: Employee, year: int) -> PayslipYear:
    """The employee's payslips of a year with the year-to-date totals.

    Args:
        employee: The employee.
        year: Calendar year.

    Returns:
        The tab's figures.
    """
    filed = _filed(employee, doc_types.PAYSLIP)
    out = PayslipYear(year)
    slips = Payslip.objects.filter(employee=employee, run__year=year).select_related("run")
    for s in slips.order_by("run__month"):
        gross = s.salary + s.bonus + s.holiday_paid
        tax_free = s.travel_allowance + s.home_allowance + s.other_allowance + s.wkr_perks
        pdf = filed.get(f"payslip:{s.pk}")
        name = f"{MONTHS[s.run.month - 1]} {year}"
        out.rows.append(
            PayslipRow(
                s, name, gross, s.wage_tax + s.pension_employee + s.car_contribution, tax_free, pdf
            )
        )
        if s.run.is_booked:
            out.booked += 1
            out.gross += gross
            out.holiday_paid += s.holiday_paid
            out.net += s.net_pay
            out.tax_free += tax_free
        else:
            out.drafts += 1
        out.pdfs += pdf is not None
    return out


@dataclass
class StatementYear:
    """One year on the Jaaropgaven tab.

    Attributes:
        statement: The year's figures (:class:`~ledgerax.payroll.services.YearStatement`).
        final: Every month the person was employed that year is booked.
        pdf: The PDF filed in the employee's documents, if any.
    """

    statement: Any
    final: bool
    pdf: Attachment | None

    @property
    def year(self) -> int:
        """The calendar year."""
        return int(self.statement.year)


def statement_years(employee: Employee, today: dt.date | None = None) -> list[StatementYear]:
    """The employee's salary statements, one per year employed, newest first.

    Args:
        employee: The employee.
        today: Reference date (for tests).

    Returns:
        Years with at least one payslip.
    """
    from ledgerax.payroll.services import year_statement

    today = today or dt.date.today()
    filed = _filed(employee, doc_types.JAAROPGAVE)
    out = []
    for year in years_employed(employee, today):
        slips = Payslip.objects.filter(employee=employee, run__year=year)
        if not slips.exists():
            continue
        drafts = slips.filter(run__status=PayRun.Status.DRAFT).exists()
        ended = employee.end_date is not None and employee.end_date.year == year
        year_over = year < today.year or (ended and employee.end_date <= today)  # type: ignore[operator]
        out.append(
            StatementYear(
                year_statement(employee, year),
                final=year_over and not drafts,
                pdf=filed.get(f"jaaropgave:{year}"),
            )
        )
    return out


@dataclass
class WkrEmployee:
    """The WKR tab of one employee and year.

    Attributes:
        year: Calendar year.
        benefits: Perks logged outside the payslip.
        free_space: Logged perks that use the WKR budget.
        targeted: Logged perks under a targeted exemption.
        payslip_perks: WKR perks paid through this employee's payslips.
        company: The company's WKR overview of the year.
    """

    year: int
    benefits: list[WkrBenefit]
    free_space: Decimal
    targeted: Decimal
    payslip_perks: Decimal
    company: Any

    @property
    def total(self) -> Decimal:
        """Everything this employee received under the WKR."""
        return self.free_space + self.targeted + self.payslip_perks

    @property
    def counted(self) -> Decimal:
        """The employee's share of the company's WKR budget use."""
        return self.free_space + self.payslip_perks

    @property
    def used_pct(self) -> int:
        """How much of the company's budget is used, in whole percent (capped at 100)."""
        free = self.company.free_space
        if not free:
            return 100 if self.company.used else 0
        return min(100, int(self.company.used * 100 / free))

    @property
    def real_pct(self) -> int:
        """How much of the company's budget is used, uncapped."""
        free = self.company.free_space
        return int(self.company.used * 100 / free) if free else 0


def wkr_employee(employee: Employee, year: int) -> WkrEmployee:
    """An employee's WKR perks of a year, with the company's budget.

    Args:
        employee: The employee.
        year: Calendar year.

    Returns:
        The tab's figures.
    """
    from ledgerax.payroll.services import wkr_overview

    benefits = list(WkrBenefit.objects.filter(employee=employee, date__year=year))
    perks = Payslip.objects.filter(
        employee=employee, run__year=year, run__status=PayRun.Status.BOOKED
    ).aggregate(t=Coalesce(Sum("wkr_perks"), ZERO))["t"]
    return WkrEmployee(
        year=year,
        benefits=benefits,
        free_space=sum((b.amount for b in benefits if b.counts), ZERO),
        targeted=sum((b.amount for b in benefits if not b.counts), ZERO),
        payslip_perks=perks,
        company=wkr_overview(employee.company, year),
    )


#: Status shown for an uploaded document of each type.
STATUS: dict[str, tuple[str, str]] = {
    doc_types.CONTRACT: ("Signed", "badge-paid"),
    doc_types.WAGE_TAX_FORM: ("Signed", "badge-paid"),
    doc_types.SALARY_RESOLUTION: ("Signed", "badge-paid"),
    doc_types.ID_COPY: ("ID checked", "badge-sent"),
    doc_types.HR: ("On file", "badge-draft"),
}


def document_rows(employee: Employee, *, can_write: bool) -> list[dict[str, Any]]:
    """The uploaded documents (not the filed payslips) for the Documents tab.

    Args:
        employee: The employee.
        can_write: Whether the user may change data.

    Returns:
        One dict per file: ``row`` (attachments row), ``type``, ``status``, ``badge``.
    """
    out = []
    for row in attachments.rows(employee, can_write=can_write):
        a = row.attachment
        if a.generated:
            continue
        code = a.category if a.category in doc_types.BY_CODE else doc_types.HR
        status, badge = STATUS.get(code, STATUS[doc_types.HR])
        out.append({"row": row, "type": doc_types.BY_CODE[code], "status": status, "badge": badge})
    return out


def missing_types(employee: Employee) -> list[doc_types.DocType]:
    """Required document types with no file.

    Args:
        employee: The employee.

    Returns:
        The missing types.
    """
    have = set(attachments.for_record(employee).values_list("category", flat=True))
    return [
        t
        for t in doc_types.DOC_TYPES
        if t.required and not (t.directors_only and not employee.is_director) and t.code not in have
    ]
