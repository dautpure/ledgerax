"""Building blocks for the PDFs Ledgerax makes: styles, header, tables and layout.

Built with ReportLab (pure Python, no browser or system libraries needed).
The files are byte-for-byte reproducible: the same figures give the same file
and hash.
"""

from __future__ import annotations

import io
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

INK = colors.HexColor("#171717")
MUTED = colors.HexColor("#737373")
RULE = colors.HexColor("#e5e5e5")
PANEL = colors.HexColor("#f5f5f5")

BASE = ParagraphStyle("base", fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
MUTED_STYLE = ParagraphStyle("muted", parent=BASE, textColor=MUTED)
BOLD = ParagraphStyle("bold", parent=BASE, fontName="Helvetica-Bold")
TITLE = ParagraphStyle(
    "title", parent=BASE, fontName="Helvetica-Bold", fontSize=16, leading=20, alignment=TA_RIGHT
)
RIGHT_MUTED = ParagraphStyle("rmuted", parent=MUTED_STYLE, alignment=TA_RIGHT)


def para(text: str, style: ParagraphStyle = BASE) -> Paragraph:
    """A paragraph with special characters escaped.

    Args:
        text: Plain text.
        style: The style.

    Returns:
        The paragraph.
    """
    safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return Paragraph(safe, style)


def header(left: list[Paragraph], right: list[Paragraph]) -> Table:
    """Two-column page header: company left, document title right.

    Args:
        left: Company block.
        right: Title block.

    Returns:
        The table.
    """
    t = Table([[left, right]], colWidths=[95 * mm, 75 * mm])
    t.setStyle(
        TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)])
    )
    return t


def amounts(rows: list[list[Any]], widths: list[float], bold_rows: tuple[int, ...] = ()) -> Table:
    """A table of amounts, right-aligned, with thin rules between rows.

    Args:
        rows: Rows; the first is the header.
        widths: Column widths.
        bold_rows: Indexes of rows to print in bold.

    Returns:
        The table.
    """
    t = Table(rows, colWidths=widths, repeatRows=1)
    style = [
        ("FONT", (0, 0), (-1, -1), "Helvetica", 9),
        ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#d4d4d4")),
        ("LINEBELOW", (0, 1), (-1, -2), 0.3, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (0, -1), 0),
    ]
    for i in bold_rows:
        style.append(("FONT", (0, i), (-1, i), "Helvetica-Bold", 9))
    t.setStyle(TableStyle(style))
    return t


def panel(rows: list[list[Any]], widths: list[float]) -> Table:
    """A grey panel with label/value pairs.

    Args:
        rows: Rows of cells.
        widths: Column widths.

    Returns:
        The table.
    """
    t = Table(rows, colWidths=widths)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), PANEL),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("FONT", (0, 0), (-1, -1), "Helvetica", 8.5),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return t


def build(story: list[Any], title: str) -> bytes:
    """Lay out a one-document PDF.

    Args:
        story: The flowables.
        title: PDF title metadata.

    Returns:
        The PDF bytes.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
        author="Ledgerax",
        creator="Ledgerax",
        invariant=1,
    )
    doc.build(story)
    return buf.getvalue()
