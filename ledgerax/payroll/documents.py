"""The employee file: signed documents, payslips and salary statements per employee.

Every file is an ordinary :class:`~ledgerax.attachments.models.Attachment` on
the employee, with a document type (``category``). People upload the signed
contract, the copy of ID, the loonheffingen form, the salary resolution and
other HR files. Ledgerax files the payslips itself when a pay run is booked,
and the salary statement (jaaropgave) when the last pay run of the year, or of
the employment, is booked. Undoing the pay run withdraws those files again;
the files themselves are kept, like every removed attachment.

How long each type is kept is in :mod:`ledgerax.payroll.doc_types`.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db.models import QuerySet

from ledgerax.attachments import services as attachments
from ledgerax.attachments.models import Attachment
from ledgerax.payroll import doc_types, pdf
from ledgerax.payroll.doc_types import JAAROPGAVE, PAYSLIP, DocType
from ledgerax.payroll.models import Employee, PayRun, Payslip

if TYPE_CHECKING:
    from ledgerax.users.models import User


def _profile(company: Any) -> Any:
    """The employer's payroll settings (imported late to avoid an import cycle).

    Args:
        company: The employer.

    Returns:
        Its :class:`~ledgerax.payroll.models.PayrollProfile`.
    """
    from ledgerax.payroll.services import profile_for

    return profile_for(company)


def _live(employee: Employee, reference: str) -> QuerySet[Attachment]:
    """Generated files of an employee made from one source, not withdrawn.

    Args:
        employee: The employee.
        reference: E.g. ``payslip:42``.

    Returns:
        The files.
    """
    return attachments.for_record(employee).filter(generated=True, reference=reference)


def _file(
    employee: Employee,
    content: bytes,
    document: str,
    period: str,
    note: str,
    category: str,
    reference: str,
    process: str,
    user: User | None,
) -> Attachment | None:
    """File one generated PDF with an employee as a new version.

    Older versions are withdrawn but kept (see
    :func:`ledgerax.attachments.services.file_generated`).

    Args:
        employee: The employee.
        content: The PDF.
        document: Dutch document name for the file name, e.g. ``loonstrook``.
        period: Period it covers, e.g. ``2026-12`` or ``2026``.
        note: Note shown next to the file.
        category: Document type.
        reference: What the file was made from.
        process: Process code that produced it.
        user: Who caused it (booked the run).

    Returns:
        The new file, or None when the same file is already there.
    """
    try:
        return attachments.file_generated(
            employee,
            content,
            document=document,
            subject=employee.number,
            period=period,
            reference=reference,
            process=process,
            note=note,
            user=user,
            category=category,
            company_slug=attachments.company_slug(employee.company),
        )
    except ValidationError:
        # The same PDF is already attached as an uploaded file: keep that one.
        return None


def file_payslip(slip: Payslip, user: User | None = None) -> Attachment | None:
    """File one payslip as a PDF with the employee.

    Args:
        slip: A payslip of a booked run.
        user: Who booked the run.

    Returns:
        The new file, or None when it was already filed.
    """
    run = slip.run
    e = slip.employee
    month = pdf.MONTHS[run.month - 1]
    return _file(
        e,
        pdf.payslip_pdf(slip, _profile(run.company)),
        "loonstrook",
        f"{run.year}-{run.month:02d}",
        f"Payslip {month} {run.year}",
        PAYSLIP,
        f"payslip:{slip.pk}",
        "pay-run",
        user,
    )


def file_jaaropgave(employee: Employee, year: int, user: User | None = None) -> Attachment | None:
    """File an employee's salary statement of a year as a PDF.

    Args:
        employee: The employee.
        year: Calendar year.
        user: Who asked for it.

    Returns:
        The new file, or None when the same statement was already filed or
        there are no booked months.
    """
    from ledgerax.payroll.services import year_statement

    s = year_statement(employee, year)
    if not s.months:
        return None
    return _file(
        employee,
        pdf.jaaropgave_pdf(s, employee.company, _profile(employee.company)),
        "jaaropgave",
        str(year),
        f"Salary statement {year}",
        JAAROPGAVE,
        f"jaaropgave:{year}",
        "jaaropgave",
        user,
    )


def _closes_year_for(run: PayRun, employee: Employee) -> bool:
    """Whether a run is the last of the year, or of the employment, for an employee.

    Args:
        run: The pay run.
        employee: An employee in it.

    Returns:
        True for December, or the month the employment ends.
    """
    end = employee.end_date
    ends_now = end is not None and (end.year, end.month) == (run.year, run.month)
    return run.month == 12 or ends_now


def after_booking(run: PayRun, user: User | None = None) -> int:
    """File the payslips of a booked run, and salary statements where the year closes.

    Also moves the retention date of each employee's files forward.

    Args:
        run: The run that was just booked.
        user: Who booked it.

    Returns:
        Number of files filed.
    """
    filed = 0
    for slip in run.payslips.select_related("employee", "run__company"):
        filed += file_payslip(slip, user) is not None
        if _closes_year_for(run, slip.employee):
            filed += file_jaaropgave(slip.employee, run.year, user) is not None
        attachments.extend_retention(slip.employee)
    return filed


def after_undo(run: PayRun) -> int:
    """Withdraw the files a run filed, because its figures may change.

    Args:
        run: The run that was just made a draft again.

    Returns:
        Number of files withdrawn.
    """
    withdrawn = 0
    label = f"pay run {run.month:02d}-{run.year} undone"
    for slip in run.payslips.select_related("employee"):
        refs = [f"payslip:{slip.pk}"]
        if _closes_year_for(run, slip.employee):
            refs.append(f"jaaropgave:{run.year}")
        for ref in refs:
            for att in _live(slip.employee, ref):
                attachments.withdraw(att, label)
                withdrawn += 1
    return withdrawn


@dataclass
class Group:
    """The files of one document type on the employee's Documents tab.

    Attributes:
        type: The document type.
        rows: The files, newest first.
        missing: The type is required for this employee and has no file.
    """

    type: DocType
    rows: list[attachments.Row] = field(default_factory=list)
    missing: bool = False


def groups(employee: Employee, *, can_write: bool) -> list[Group]:
    """An employee's files sorted into their document types.

    Files without a type (added before types existed, or from the general
    attachments card) are shown under "Other HR files".

    Args:
        employee: The employee.
        can_write: Whether the user may change data.

    Returns:
        One group per type, in the order of :data:`~ledgerax.payroll.doc_types.DOC_TYPES`.
    """
    by_code = {
        t.code: Group(t)
        for t in doc_types.DOC_TYPES
        if not (t.directors_only and not employee.is_director)
    }
    for row in attachments.rows(employee, can_write=can_write):
        code = row.attachment.category if row.attachment.category in by_code else doc_types.HR
        by_code[code].rows.append(row)
    for g in by_code.values():
        g.missing = g.type.required and not g.rows
    return list(by_code.values())


def missing_counts(employees: list[Employee]) -> dict[int, list[str]]:
    """Required documents that are not on file, per employee, in a few queries.

    Args:
        employees: Employees of one company.

    Returns:
        Employee id -> labels of the missing required documents.
    """
    if not employees:
        return {}
    from django.contrib.contenttypes.models import ContentType

    have: dict[int, set[str]] = {e.pk: set() for e in employees}
    rows = Attachment.objects.filter(
        content_type=ContentType.objects.get_for_model(Employee),
        object_id__in=list(have),
        removed_at__isnull=True,
    ).values_list("object_id", "category")
    for object_id, category in rows:
        have[object_id].add(category)
    out: dict[int, list[str]] = {}
    for e in employees:
        out[e.pk] = [
            t.label
            for t in doc_types.DOC_TYPES
            if t.required
            and not (t.directors_only and not e.is_director)
            and t.code not in have[e.pk]
        ]
    return out


def status_facts(employee: Employee, today: dt.date | None = None) -> dict[str, Any]:
    """The facts on top of the employee card: pay, pension, car, 30% ruling, AOW.

    Args:
        employee: The employee.
        today: Reference date (for tests).

    Returns:
        Template context.
    """
    from ledgerax.payroll import calc, dga
    from ledgerax.payroll.rates import rates_for

    today = today or dt.date.today()
    rates, _ = rates_for(today.year)
    return {
        "yearly": dga.yearly_salary(employee),
        "aow": bool(employee.birth_date) and calc.reached_aow_age(employee, today, rates),
        "employed": employee.end_date is None or employee.end_date >= today,
    }
