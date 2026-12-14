"""Types of employee documents and how long each must be kept.

Dutch rules, in short:

* The **copy of the ID** and the **loonheffingen form**
  (opgaaf gegevens voor de loonheffingen) must be kept for **5 years after
  the end of employment** (Wet op de loonbelasting, art. 28 and the
  implementing regulation).
* The rest of the payroll records (contracts, salary resolutions, payslips,
  salary statements) falls under the general **7-year** tax retention
  (AWR art. 52). Ledgerax keeps contracts and other HR files for 7 years
  after the employment ends, because they stay relevant as long as the
  employment runs.

While someone is still employed the end is unknown, so the retention date
rolls forward: it is always at least the given number of years after the
current year, and it is extended again whenever the employee is saved or a
pay run is booked. Retention dates only ever move later.

This module imports nothing from the rest of Ledgerax, so the attachments
registry can use it without an import cycle.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DocType:
    """A kind of employee document.

    Attributes:
        code: Stored in ``Attachment.category``.
        label: Name on screen.
        years_after_end: Years to keep it after the year employment ends;
            0 when only the general rule (7 years after upload) applies.
        hint: What belongs here, shown in the upload form.
        required: Every employee should have one (shown as a checklist).
        directors_only: Only asked for directors (a salary resolution).
        generated: Filed by Ledgerax, not uploaded.
    """

    code: str
    label: str
    years_after_end: int
    hint: str
    required: bool = False
    directors_only: bool = False
    generated: bool = False


ID_COPY = "id_copy"
WAGE_TAX_FORM = "wage_tax_form"
CONTRACT = "contract"
SALARY_RESOLUTION = "salary_resolution"
PAYSLIP = "payslip"
JAAROPGAVE = "jaaropgave"
HR = "hr"

DOC_TYPES: tuple[DocType, ...] = (
    DocType(
        CONTRACT,
        "Signed employment or director agreement",
        7,
        "The signed agreement and any later amendments.",
        required=True,
    ),
    DocType(
        ID_COPY,
        "Copy of ID",
        5,
        "Passport or ID card, front and back (not a driving licence). BSN visible.",
        required=True,
    ),
    DocType(
        WAGE_TAX_FORM,
        "Loonheffingen form",
        5,
        "The signed opgaaf gegevens voor de loonheffingen, with the tax credit choice.",
        required=True,
    ),
    DocType(
        SALARY_RESOLUTION,
        "Salary resolution",
        7,
        "The signed shareholders' resolution setting the director's salary.",
        required=True,
        directors_only=True,
    ),
    DocType(PAYSLIP, "Payslips", 0, "Filed by Ledgerax when a pay run is booked.", generated=True),
    DocType(
        JAAROPGAVE,
        "Salary statements (jaaropgave)",
        0,
        "Filed by Ledgerax when the last pay run of the year is booked.",
        generated=True,
    ),
    DocType(
        HR,
        "Other HR files",
        7,
        "Appraisals, sick-leave letters, training certificates, termination letters.",
    ),
)

BY_CODE: dict[str, DocType] = {t.code: t for t in DOC_TYPES}

#: Choices for the upload form: the types a person uploads.
UPLOAD_CHOICES: tuple[tuple[str, str], ...] = tuple(
    (t.code, t.label) for t in DOC_TYPES if not t.generated
)

#: Every type, for validation.
ALL_CHOICES: tuple[tuple[str, str], ...] = tuple((t.code, t.label) for t in DOC_TYPES)


def keep_until(employee: Any, category: str, today: dt.date | None = None) -> dt.date | None:
    """Last day an employee document must be kept, on top of the general rule.

    Args:
        employee: The :class:`~ledgerax.payroll.models.Employee`.
        category: The document type code.
        today: Reference date (for tests).

    Returns:
        31 December of the end year plus the type's years, rolling with the
        current year while the person is employed; None when the type has
        no rule tied to the employment.
    """
    doc_type = BY_CODE.get(category)
    years = doc_type.years_after_end if doc_type else BY_CODE[HR].years_after_end
    if not years:
        return None
    today = today or dt.date.today()
    end = employee.end_date
    base_year = end.year if end is not None and end <= today else today.year
    return dt.date(base_year + years, 12, 31)
