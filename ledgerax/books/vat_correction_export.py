"""Export of a VAT correction: CSV, PDF and plain text to copy into the suppletie form.

The suppletie form asks for the full corrected amount of every box plus the VAT
declared before, not for the differences, so the text to copy holds those.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from reportlab.lib.units import mm
from reportlab.platypus import Spacer

from ledgerax.books.vat_correction import Case
from ledgerax.core.csv_export import csv_bytes
from ledgerax.core.pdf import BOLD, MUTED_STYLE, RIGHT_MUTED, TITLE, amounts, build, header, para
from ledgerax.web.templatetags.ui import whole

HEADINGS = (
    "Box",
    "Description",
    "Turnover previously filed",
    "Turnover corrected",
    "Turnover difference",
    "VAT previously filed",
    "VAT corrected",
    "VAT difference",
)


def filename(case: Case, extension: str) -> str:
    """The name of an exported file.

    Args:
        case: The correction.
        extension: ``csv`` or ``pdf``.

    Returns:
        E.g. ``vat-correction-2026-q3.pdf``.
    """
    return f"vat-correction-{case.period.year}-q{case.period.quarter}.{extension}"


def copy_text(case: Case) -> str:
    """The figures for Mijn Belastingdienst Zakelijk, one box per line.

    Args:
        case: The correction.

    Returns:
        The corrected amounts in form order, then the VAT declared before.
    """
    lines = [f"Suppletie {case.period}", ""]
    for r in case.rows:
        parts = []
        if r.turnover_after is not None:
            parts.append(f"turnover {whole(r.turnover_after)}")
        if r.vat_after is not None:
            parts.append(f"VAT {whole(r.vat_after)}")
        lines.append(f"{r.box}  {', '.join(parts)}")
    due = case.to_pay
    lines += [
        "",
        f"VAT declared before: {whole(case.declared_before)}",
        f"{'Refund' if due < 0 else 'Still to pay'}: {whole(abs(due))}",
    ]
    return "\n".join(lines)


def case_csv(case: Case) -> bytes:
    """The box-by-box comparison as a CSV file.

    Args:
        case: The correction.

    Returns:
        The file, in whole euros as on the form.
    """
    rows: list[tuple[object, ...]] = [
        ("Company", case.period.company.name),
        ("Quarter", str(case.period)),
        (),
        HEADINGS,
    ]
    rows += [
        (
            r.box,
            r.label,
            r.turnover_before,
            r.turnover_after,
            r.turnover_diff,
            r.vat_before,
            r.vat_after,
            r.vat_diff,
        )
        for r in case.rows
    ]
    return csv_bytes(rows)


def status_text(case: Case) -> str:
    """One line that says how the correction is declared.

    Args:
        case: The correction.

    Returns:
        The sentence.
    """
    if case.is_filed and case.row is not None and case.row.filed_on is not None:
        ref = f", reference {case.row.reference}" if case.row.reference else ""
        return f"Suppletie filed on {case.row.filed_on:%d-%m-%Y}{ref}."
    if case.route == "next_return":
        return "Declared in the next regular VAT return."
    if case.required or case.route == "suppletie":
        return f"Suppletie to be filed by {case.deadline:%d-%m-%Y}. Not filed yet."
    return "Can generally be corrected in the next regular VAT return."


def case_pdf(case: Case, today: dt.date) -> bytes:
    """The box-by-box comparison as a one-page PDF.

    Args:
        case: The correction.
        today: Date printed as "made on".

    Returns:
        The PDF bytes.
    """
    company = case.period.company
    left = [para(company.name, BOLD)]
    if company.vat_number:
        left.append(para(f"VAT number {company.vat_number}", MUTED_STYLE))

    def money(value: Decimal | None) -> str:
        """A whole-euro amount, or nothing for a box without one."""
        return whole(value)

    table: list[list[Any]] = [
        ["Box", "Turnover filed", "Corrected", "Difference", "VAT filed", "Corrected", "Difference"]
    ]
    for r in case.rows:
        table.append(
            [
                para(f"{r.box} {r.label}"),
                money(r.turnover_before),
                money(r.turnover_after),
                money(r.turnover_diff),
                money(r.vat_before),
                money(r.vat_after),
                money(r.vat_diff),
            ]
        )
    totals = tuple(i for i, r in enumerate(case.rows, start=1) if r.is_total)
    postings: list[list[Any]] = [["Posting", "Date"]]
    postings += [[para(f"{e.number} {e.description}"), f"{e.date:%d-%m-%Y}"] for e in case.entries]
    story: list[Any] = [
        header(
            left,
            [
                para("VAT correction", TITLE),
                para(f"{case.period}", RIGHT_MUTED),
                para(f"Made on {today:%d-%m-%Y}", RIGHT_MUTED),
            ],
        ),
        Spacer(1, 6 * mm),
        para(status_text(case)),
        para("Whole euros, rounded as on the return form.", MUTED_STYLE),
        Spacer(1, 4 * mm),
        amounts(table, [56 * mm, *([19 * mm] * 6)], totals),
        Spacer(1, 6 * mm),
        amounts(postings, [140 * mm, 30 * mm]),
    ]
    return build(story, f"VAT correction {case.period} {company.name}")
