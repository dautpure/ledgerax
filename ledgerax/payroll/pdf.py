"""PDF versions of the payslip and the salary statement (jaaropgave), for the employee's file.

The printable HTML pages stay the way to view and print them; these PDFs are
what Ledgerax files with the employee when a pay run is booked, so the file
shows exactly what was booked even if the HTML layout changes later. They are
built with ReportLab (pure Python, no browser or system libraries needed) and
are byte-for-byte reproducible: the same figures give the same file and hash.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from ledgerax.core.pdf import (
    BOLD,
    MUTED,
    MUTED_STYLE,
    RIGHT_MUTED,
    TITLE,
    amounts,
    build,
    header,
    panel,
    para,
)
from ledgerax.web.templatetags.ui import eur

if TYPE_CHECKING:
    from ledgerax.payroll.models import PayrollProfile, Payslip
    from ledgerax.payroll.services import YearStatement
    from ledgerax.tenancy.models import Company

MONTHS = [dt.date(2000, m, 1).strftime("%B") for m in range(1, 13)]


def _employer(company: Company, profile: PayrollProfile | None) -> list[Paragraph]:
    """The employer's name and address block.

    Args:
        company: The employer.
        profile: Its payroll settings, for the payroll tax number.

    Returns:
        Paragraphs.
    """
    out = [para(company.name, BOLD)]
    if company.address_line:
        out.append(para(company.address_line))
    if company.postal_code or company.city:
        out.append(para(f"{company.postal_code} {company.city}".strip()))
    if company.kvk_number:
        out.append(para(f"KvK {company.kvk_number}", MUTED_STYLE))
    if profile is not None and profile.payroll_tax_number:
        out.append(para(f"Payroll tax number {profile.payroll_tax_number}", MUTED_STYLE))
    return out


def _row(
    label: str,
    taxable: Decimal | None = None,
    deduction: Decimal | None = None,
    paid: Decimal | None = None,
    *,
    minus: bool = False,
) -> list[str]:
    """One payslip line.

    Args:
        label: Description.
        taxable: Amount in the taxable column.
        deduction: Amount in the deduction column.
        paid: Amount in the paid column.
        minus: Show the taxable amount as a reduction.

    Returns:
        The cells.
    """
    tax = (
        f"- {eur(taxable)}"
        if minus and taxable is not None
        else eur(taxable)
        if taxable is not None
        else ""
    )
    return [
        label,
        tax,
        eur(deduction) if deduction is not None else "",
        eur(paid) if paid is not None else "",
    ]


def payslip_pdf(slip: Payslip, profile: PayrollProfile | None = None) -> bytes:
    """A payslip as a PDF, with the same lines as the printable payslip.

    Args:
        slip: The payslip (with its run and employee).
        profile: The employer's payroll settings.

    Returns:
        The PDF bytes.
    """
    run, e = slip.run, slip.employee
    month = MONTHS[run.month - 1]
    story: list[Any] = [
        header(
            _employer(run.company, profile),
            [
                para("Payslip", TITLE),
                para(f"Loonstrook {month} {run.year}", RIGHT_MUTED),
                para(f"Paid on {run.pay_date:%d-%m-%Y}", RIGHT_MUTED),
            ],
        ),
        Spacer(1, 6 * mm),
    ]
    person = [para(e.name, BOLD)]
    if e.address:
        person += [para(e.address), para(f"{e.postal_code} {e.city}".strip())]
    facts = [
        ["Personnel no.", e.number],
        ["Job", e.job_title or "-"],
        ["Employed since", f"{e.start_date:%d-%m-%Y}"],
        ["Hours per week", f"{e.hours_per_week.normalize():f}"],
        ["Tax credit applied", "Yes" if slip.tax_credit else "No"],
        ["Days paid", f"{slip.days_worked} of {slip.days_in_month}"],
    ]
    facts_table = Table(facts, colWidths=[30 * mm, 45 * mm])
    facts_table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, -1), "Helvetica", 8.5),
                ("TEXTCOLOR", (0, 0), (0, -1), MUTED),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ]
        )
    )
    story += [panel([[person, facts_table]], [90 * mm, 80 * mm]), Spacer(1, 6 * mm)]

    rows = [["Description", "Taxable", "Deduction", "Paid"]]
    rows.append(_row("Salary (salaris)", slip.salary, paid=slip.salary))
    if slip.bonus:
        rows.append(_row("Bonus / one-off pay", slip.bonus, paid=slip.bonus))
    if slip.holiday_paid:
        rows.append(
            _row("Holiday allowance (vakantiegeld)", slip.holiday_paid, paid=slip.holiday_paid)
        )
    if slip.travel_taxed:
        rows.append(
            _row(
                "Travel allowance above the tax-free maximum",
                slip.travel_taxed,
                paid=slip.travel_taxed,
            )
        )
    if slip.car_addition:
        rows.append(_row("Company car addition (bijtelling)", slip.car_addition))
    if slip.pension_employee:
        rows.append(
            _row("Pension contribution", slip.pension_employee, slip.pension_employee, minus=True)
        )
    if slip.ruling_allowance:
        rows.append(_row("30% ruling, tax-free part", slip.ruling_allowance, minus=True))
    wage_row = len(rows)
    rows.append(_row("Wage for wage tax (loon voor de loonheffingen)", slip.taxable_wage))
    tax_label = "Wage tax (loonheffing)"
    if slip.special_tax:
        tax_label += f", of which special rate {eur(slip.special_tax)}"
    rows.append(_row(tax_label, deduction=slip.wage_tax))
    if slip.car_contribution:
        rows.append(_row("Own contribution company car", deduction=slip.car_contribution))
    if slip.travel_allowance:
        km = f"{slip.travel_km.normalize():f}"
        # With a taxed part the tax-free row is not km x rate, so leave the rate out.
        rate = f" at {eur(slip.travel_rate)}" if slip.travel_rate and not slip.travel_taxed else ""
        rows.append(_row(f"Travel allowance, {km} km{rate} (tax-free)", paid=slip.travel_allowance))
    if slip.home_allowance:
        rows.append(
            _row(f"Working from home, {slip.home_days} days (tax-free)", paid=slip.home_allowance)
        )
    if slip.other_allowance:
        rows.append(_row("Expense reimbursements (tax-free)", paid=slip.other_allowance))
    if slip.wkr_perks:
        rows.append(_row("Allowances under the WKR (tax-free)", paid=slip.wkr_perks))
    net_label = f"Net pay to {e.iban}" if e.iban else "Net pay"
    rows.append(_row(net_label, paid=slip.net_pay))
    story += [
        amounts(rows, [86 * mm, 28 * mm, 28 * mm, 28 * mm], (wage_row, len(rows) - 1)),
        Spacer(1, 6 * mm),
    ]

    employer = [
        ["Employer pays on top", ""],
        ["WW premium (AWf)", eur(slip.awf)],
        ["WIA premium (Aof)", eur(slip.aof)],
        ["Whk premium", eur(slip.whk)],
        ["Zvw levy", eur(slip.zvw)],
    ]
    if slip.pension_employer:
        employer.append(["Employer pension", eur(slip.pension_employer)])
    wages = [
        ["Premium wages", ""],
        ["Employee insurances (SV)", eur(slip.sv_wage)],
        ["Zvw", eur(slip.zvw_wage)],
        ["Holiday allowance earned", eur(slip.holiday_accrual)],
    ]
    story.append(
        Table(
            [[amounts(employer, [50 * mm, 30 * mm]), amounts(wages, [50 * mm, 30 * mm])]],
            colWidths=[85 * mm, 85 * mm],
            style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)],
        )
    )
    if slip.notes:
        story += [Spacer(1, 4 * mm), para(slip.notes, MUTED_STYLE)]
    return build(story, f"Payslip {month} {run.year} {e.name}")


def jaaropgave_pdf(
    s: YearStatement, company: Company, profile: PayrollProfile | None = None
) -> bytes:
    """A salary statement (jaaropgave) as a PDF.

    Args:
        s: The year's figures for one employee.
        company: The employer.
        profile: The employer's payroll settings.

    Returns:
        The PDF bytes.
    """
    e, t = s.employee, s.totals
    story: list[Any] = [
        header(
            [para("Employer (werkgever)", MUTED_STYLE), *_employer(company, profile)],
            [para(f"Salary statement {s.year}", TITLE), para(f"Jaaropgave {s.year}", RIGHT_MUTED)],
        ),
        Spacer(1, 6 * mm),
    ]
    person = [para("Employee (werknemer)", MUTED_STYLE), para(e.name, BOLD)]
    if e.address:
        person.append(para(f"{e.address}, {e.postal_code} {e.city}".strip()))
    born = f" - born {e.birth_date:%d-%m-%Y}" if e.birth_date else ""
    person.append(para(f"BSN {e.bsn or '-'}{born} - personnel no. {e.number}"))
    story += [panel([[person]], [170 * mm]), Spacer(1, 6 * mm)]
    rows = [
        ["", ""],
        ["Period", f"{s.first:%d-%m-%Y} to {s.last:%d-%m-%Y}"],
        ["Wage for wage tax (fiscaal loon)", eur(t.taxable_wage)],
        ["Wage tax / national insurance withheld (ingehouden loonheffing)", eur(t.wage_tax)],
        ["Payroll tax credit applied (loonheffingskorting)", "Yes" if s.tax_credit else "No"],
        ["Labour tax credit applied (verrekende arbeidskorting)", eur(t.labour_credit)],
        ["Wage for the Zvw (bijdrageloon Zvw)", eur(t.zvw_wage)],
        ["Zvw employer levy (werkgeversheffing Zvw)", eur(t.zvw)],
    ]
    if t.car_addition:
        rows.append(["Private use company car (bijtelling)", eur(t.car_addition)])
    if t.pension_employee:
        rows.append(["Own pension contributions", eur(t.pension_employee)])
    rows.append(["Net pay received", eur(t.net_pay)])
    story += [
        amounts(rows, [125 * mm, 45 * mm], (2, 3)),
        Spacer(1, 6 * mm),
        para(
            "Use these figures for your income tax return. Keep this statement. "
            f"Based on {s.months} booked month(s).",
            MUTED_STYLE,
        ),
    ]
    return build(story, f"Jaaropgave {s.year} {e.name}")
