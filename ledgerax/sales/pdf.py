"""The invoice or credit note as a PDF file, in the company's own design.

Prints the same :class:`~ledgerax.sales.layout.PrintDocument` as the print
page (``templates/sales/print.html``), so both always say the same. Keep the
two alike when a design changes. Made with ReportLab: no browser is needed, so
the app can attach the file to an e-mail.
"""

from __future__ import annotations

import io
import re
from functools import cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import segno
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Flowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from ledgerax.sales.layout import PrintDocument, invoice_context
from ledgerax.sales.models import Invoice, InvoiceSettings
from ledgerax.sales.texts import format_amount, format_number, text

#: Inter with figures of equal width (needed to line up amounts), under the
#: SIL Open Font License in ``fonts/OFL.txt``. The standard PDF fonts lack
#: letters such as ł and š.
FONTS = Path(__file__).parent / "fonts"
REGULAR, STRONG = "Inter", "Inter-SemiBold"

INK = colors.HexColor("#262626")
DARK = colors.HexColor("#171717")
MUTED = colors.HexColor("#737373")
RULE = colors.HexColor("#e5e5e5")
WARNING = colors.HexColor("#92400e")
WARNING_BG = colors.HexColor("#fffbeb")

MARGIN = 18 * mm
WIDTH = A4[0] - 2 * MARGIN
Template = InvoiceSettings.Template


@cache
def _fonts() -> None:
    """Load the fonts, once per process."""
    pdfmetrics.registerFont(TTFont(REGULAR, FONTS / "Inter-Regular.ttf"))
    pdfmetrics.registerFont(TTFont(STRONG, FONTS / "Inter-SemiBold.ttf"))


class QrCode(Flowable):
    """A QR code drawn as squares, so it stays sharp at any size.

    Attributes:
        code: The code.
        size: Width and height, including the white margin scanners need.
    """

    def __init__(self, code: segno.QRCode, size: float) -> None:
        super().__init__()
        self.code = code
        self.width = self.height = size

    def draw(self) -> None:
        """Draw the dark squares; neighbours in a row are one rectangle."""
        rows = [bytes(row) for row in self.code.matrix_iter(border=4)]
        step = self.width / len(rows)
        self.canv.setFillColor(colors.black)
        path = self.canv.beginPath()
        for y, row in enumerate(rows):
            for run in re.finditer(rb"\x01+", row):
                path.rect(
                    run.start() * step,
                    self.height - (y + 1) * step,
                    (run.end() - run.start()) * step,
                    step,
                )
        self.canv.drawPath(path, stroke=0, fill=1)


def _numbered(doc: PrintDocument, accent: colors.Color) -> type[Canvas]:
    """A canvas that ends every page with the company's details and the page number.

    Args:
        doc: The document.
        accent: Colour of the line above the footer.

    Returns:
        The canvas class for ReportLab.
    """
    company = doc.company
    parts = [company.name]
    if company.kvk_number:
        parts.append(f"KvK {company.kvk_number}")
    if company.vat_number:
        parts.append(f"{text(doc.language, 'vat_number')} {company.vat_number}")
    if company.iban:
        parts.append(f"IBAN {company.iban}")
    line = "   ·   ".join(parts)

    class Numbered(Canvas):
        """Holds the pages back until their number is known."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.pages: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802 - ReportLab's name
            """Keep the page for later."""
            self.pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            """Add the footers and write the file."""
            for number, page in enumerate(self.pages, start=1):
                self.__dict__.update(page)
                self.setStrokeColor(accent)
                self.setLineWidth(0.5)
                self.line(MARGIN, 15 * mm, A4[0] - MARGIN, 15 * mm)
                self.setFillColor(MUTED)
                room = WIDTH - 12 * mm
                size = min(7.5, 7.5 * room / pdfmetrics.stringWidth(line, REGULAR, 7.5))
                self.setFont(REGULAR, size)
                self.drawString(MARGIN, 11 * mm, line)
                if len(self.pages) > 1:
                    self.setFont(REGULAR, 7.5)
                    self.drawRightString(A4[0] - MARGIN, 11 * mm, f"{number} / {len(self.pages)}")
                super().showPage()
            super().save()

    return Numbered


class _Layout:
    """Builds the parts of one document in one design."""

    def __init__(self, doc: PrintDocument, design: InvoiceSettings, footer: str) -> None:
        self.doc = doc
        self.design = design
        self.footer = footer
        self.compact = design.template == Template.COMPACT
        self.modern = design.template == Template.MODERN
        self.accent = colors.HexColor(design.accent)
        self.heading = colors.HexColor(design.accent_text)
        self.on_accent = colors.HexColor(design.text_on_accent)
        size = 8 if self.compact else 9
        self.base = ParagraphStyle(
            "base", fontName=REGULAR, fontSize=size, leading=size * 1.5, textColor=INK
        )
        self.muted = ParagraphStyle("muted", parent=self.base, textColor=MUTED)
        self.strong = ParagraphStyle("strong", parent=self.base, fontName=STRONG, textColor=DARK)
        self.right = ParagraphStyle("right", parent=self.base, alignment=TA_RIGHT)
        self.small = ParagraphStyle(
            "small", parent=self.muted, fontSize=size - 1.5, leading=(size - 1.5) * 1.45
        )

    def t(self, key: str) -> str:
        """A fixed text in the document's language.

        Args:
            key: Key of the text.

        Returns:
            The text.
        """
        return text(self.doc.language, key)

    def money(self, value: Any) -> str:
        """An amount in the document's language.

        Args:
            value: The amount.

        Returns:
            E.g. ``€ 1.250,00``.
        """
        return format_amount(value, self.doc.language)

    def p(self, value: str, style: ParagraphStyle | None = None, *, lines: bool = False) -> Any:
        """A paragraph of plain text.

        Args:
            value: The text; characters with a meaning in markup are escaped.
            style: The style; the base style when empty.
            lines: Keep the user's own line breaks.

        Returns:
            The paragraph.
        """
        safe = escape(value)
        if lines:
            safe = safe.replace("\r\n", "\n").replace("\n", "<br/>")
        return Paragraph(safe, style or self.base)

    def variant(self, style: ParagraphStyle, **changes: Any) -> ParagraphStyle:
        """A style with some changes.

        Args:
            style: The style to start from.
            **changes: What differs.

        Returns:
            The new style.
        """
        return ParagraphStyle("variant", parent=style, **changes)

    def grid(self, cells: list[Any], widths: list[float], *extra: Any) -> Table:
        """Blocks side by side without lines or outer padding.

        Args:
            cells: The blocks.
            widths: Their widths.
            *extra: More table style commands.

        Returns:
            The table.
        """
        table = Table([cells], colWidths=widths, hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                    *extra,
                ]
            )
        )
        return table

    def logo(self, width: float, height: float, align: str = "LEFT") -> Image | None:
        """The company's logo within a box.

        Args:
            width: Most it may be wide.
            height: Most it may be high.
            align: ``LEFT`` or ``RIGHT``.

        Returns:
            The image, or None without a logo.
        """
        if not self.design.logo:
            return None
        data = bytes(self.design.logo)
        w, h = ImageReader(io.BytesIO(data)).getSize()
        # 96 pixels an inch, as in the browser; never larger than that.
        scale = min(width / w, height / h, 72 / 96)
        return Image(io.BytesIO(data), width=w * scale, height=h * scale, hAlign=align)

    def customer(self) -> list[Any]:
        """Name, address and VAT number of the customer."""
        contact = self.doc.contact
        eyebrow = self.variant(self.small, fontName=STRONG)
        out = [self.p(self.t("bill_to").upper(), eyebrow), self.p(contact.name, self.strong)]
        out += [self.p(line) for line in self.doc.contact_address]
        if contact.vat_number:
            out.append(self.p(f"{self.t('vat_number')} {contact.vat_number}"))
        return out

    def seller(self) -> list[Any]:
        """Name, address and e-mail address of the seller."""
        company = self.doc.company
        out = [self.p(company.name, self.strong)]
        out += [self.p(line) for line in self.doc.company_address]
        if company.email:
            out.append(self.p(company.email))
        return out

    def details(self, width: float) -> Table:
        """Dates and references, label left and value right.

        Args:
            width: Width of the block.

        Returns:
            The table.
        """
        rows = [
            [self.p(label, self.muted), self.p(value, self.right)]
            for label, value in self.doc.details
        ]
        table = Table(rows, colWidths=[width * 0.42, width * 0.58])
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )
        return table

    def header(self) -> list[Any]:
        """Everything above the lines."""
        doc = self.doc
        gap = 8 * mm
        if self.modern or self.compact:
            third = (WIDTH - 2 * gap) / 3
            blocks = self.grid(
                [self.customer(), "", self.seller(), "", self.details(third)],
                [third, gap, third, gap, third],
            )
        if self.modern:
            on = {"textColor": self.on_accent}
            name = self.logo(55 * mm, 16 * mm) or self.p(
                doc.company.name,
                self.variant(self.strong, fontSize=14, leading=18, **on),
            )
            if isinstance(name, Image):
                name = Table(
                    [[name]],
                    style=[
                        ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                        ("ROUNDEDCORNERS", [4, 4, 4, 4]),
                    ],
                    hAlign="LEFT",
                )
            title = [
                self.p(
                    doc.title,
                    self.variant(self.right, fontName=STRONG, fontSize=17, leading=22, **on),
                ),
                self.p(doc.number, self.variant(self.right, **on)),
            ]
            band = self.grid(
                [name, title],
                [WIDTH * 0.55, WIDTH * 0.45],
                ("BACKGROUND", (0, 0), (-1, -1), self.accent),
                ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (0, -1), 16),
                ("RIGHTPADDING", (-1, 0), (-1, -1), 16),
                ("TOPPADDING", (0, 0), (-1, -1), 13),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 13),
            )
            return [band, Spacer(0, 8 * mm), blocks, Spacer(0, 10 * mm)]
        if self.compact:
            title = self.p(
                f"{doc.title}  {doc.number}",
                self.variant(self.strong, fontSize=13, leading=17, textColor=self.heading),
            )
            name = self.logo(50 * mm, 13 * mm, "RIGHT") or self.p(
                doc.company.name,
                self.variant(self.strong, fontSize=11, leading=14, alignment=TA_RIGHT),
            )
            top = self.grid(
                [title, name],
                [WIDTH * 0.6, WIDTH * 0.4],
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LINEBELOW", (0, 0), (-1, -1), 1.5, self.accent),
            )
            return [top, Spacer(0, 5 * mm), blocks, Spacer(0, 6 * mm)]
        logo = self.logo(60 * mm, 20 * mm)
        seller = [logo, Spacer(0, 4 * mm), *self.seller()] if logo else self.seller()
        title = [
            self.p(
                doc.title,
                self.variant(
                    self.right, fontName=STRONG, fontSize=17, leading=22, textColor=self.heading
                ),
            ),
            self.p(doc.number, self.right),
        ]
        half = (WIDTH - gap) / 2
        return [
            self.grid([seller, "", title], [half, gap, half]),
            Spacer(0, 11 * mm),
            self.grid([self.customer(), "", self.details(half)], [half, gap, half]),
            Spacer(0, 11 * mm),
        ]

    def lines(self) -> Table:
        """The document lines, with the headings repeated on every page."""
        lang = self.doc.language
        head = self.variant(self.small, fontName=STRONG)
        if self.modern:
            head = self.variant(head, textColor=self.on_accent)
        head_right = self.variant(head, alignment=TA_RIGHT)
        keys = ("description", "quantity", "price", "vat", "amount")
        rows = [
            [self.p(self.t(k).upper(), head_right if i else head) for i, k in enumerate(keys)],
            *(
                [
                    self.p(line.description),
                    self.p(format_number(line.quantity, lang), self.right),
                    self.p(self.money(line.unit_price), self.right),
                    self.p(f"{format_number(line.vat_percent, lang)}%", self.right),
                    self.p(self.money(line.net_amount), self.right),
                ]
                for line in self.doc.lines
            ),
        ]
        side = 8 if self.modern else 0
        pad = 2.5 if self.compact else 5
        style: list[Any] = [
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("LEFTPADDING", (0, 0), (0, -1), side),
            ("RIGHTPADDING", (-1, 0), (-1, -1), side),
            ("TOPPADDING", (0, 0), (-1, -1), pad),
            ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE),
        ]
        if self.modern:
            style.append(("BACKGROUND", (0, 0), (-1, 0), self.accent))
        else:
            style.append(("LINEBELOW", (0, 0), (-1, 0), 0.75, self.accent))
        fixed = [17 * mm, 29 * mm, 15 * mm, 31 * mm]
        table = Table(rows, colWidths=[WIDTH - sum(fixed), *fixed], repeatRows=1)
        table.setStyle(TableStyle(style))
        return table

    def totals(self) -> Table:
        """Subtotal, VAT per rate and total."""
        doc, lang = self.doc, self.doc.language
        rows = [[self.p(self.t("subtotal")), self.p(self.money(doc.subtotal), self.right)]]
        for r in doc.vat_rows:
            label = self.t("vat_over").format(
                rate=format_number(r.rate, lang), base=self.money(r.base)
            )
            rows.append([self.p(label), self.p(self.money(r.vat), self.right)])
        big = self.variant(self.strong, fontSize=self.base.fontSize + 2)
        rows.append(
            [
                self.p(self.t("total"), big),
                self.p(self.money(doc.total), self.variant(big, alignment=TA_RIGHT)),
            ]
        )
        table = Table(rows, colWidths=[52 * mm, 33 * mm], hAlign="RIGHT")
        table.setStyle(
            TableStyle(
                [
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8 if self.modern else 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 1),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                    ("LINEABOVE", (0, -1), (-1, -1), 0.75, self.accent),
                    ("TOPPADDING", (0, -1), (-1, -1), 5),
                ]
            )
        )
        return table

    def payment(self) -> Any:
        """The QR code with the payment details, or the payment request in words."""
        doc = self.doc
        if doc.qr is None:
            return self.p(doc.payment_line) if doc.payment_line else None
        amount = self.money(doc.qr.amount)
        if doc.qr.amount != doc.total:
            amount = f"{amount} {self.t('still_open')}"
        rows = [(self.t("amount"), amount)]
        if doc.due:
            rows.append((self.t("pay_before"), doc.due))
        rows += [
            ("IBAN", doc.company.iban),
            (self.t("account_name"), doc.company.name),
            (self.t("payment_description"), doc.qr.reference),
        ]
        facts = Table(
            [[self.p(label, self.muted), self.p(value)] for label, value in rows],
            colWidths=[34 * mm, 86 * mm],
            hAlign="LEFT",
            style=[
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ],
        )
        words = [
            self.p(self.t("scan_to_pay"), self.strong),
            Spacer(0, 4),
            facts,
            Spacer(0, 5),
            self.p(self.t("qr_hint"), self.small),
        ]
        return self.grid(
            [QrCode(doc.qr.code, 36 * mm), words],
            [44 * mm, WIDTH - 44 * mm],
            ("BOX", (0, 0), (-1, -1), 0.6, RULE),
            ("ROUNDEDCORNERS", [6, 6, 6, 6]),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (0, -1), 5),
            ("RIGHTPADDING", (-1, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        )

    def story(self) -> list[Any]:
        """The whole document, top to bottom."""
        doc = self.doc
        out: list[Any] = []
        if doc.warning:
            style = self.variant(
                self.strong, textColor=WARNING, backColor=WARNING_BG, borderPadding=5, alignment=1
            )
            out += [self.p(doc.warning, style), Spacer(0, 7 * mm)]
        out += [*self.header(), self.lines(), Spacer(0, 6 * mm), KeepTogether(self.totals())]
        for remark in doc.remarks:
            out += [Spacer(0, 5 * mm), self.p(remark, self.strong)]
        if doc.notes:
            out += [Spacer(0, 5 * mm), self.p(doc.notes, lines=True)]
        payment = self.payment()
        if payment is not None:
            out += [Spacer(0, 8 * mm), KeepTogether(payment)]
        if self.footer:
            out += [Spacer(0, 7 * mm), self.p(self.footer, self.muted, lines=True)]
        return out


def render(doc: PrintDocument, design: InvoiceSettings) -> bytes:
    """Make the PDF of a document.

    Args:
        doc: What to print.
        design: How to print it.

    Returns:
        The file. The same contents always give the same bytes.
    """
    _fonts()
    layout = _Layout(doc, design, design.footer(doc.language))
    out = io.BytesIO()
    template = SimpleDocTemplate(
        out,
        pagesize=A4,
        # ReportLab keeps 6 points free inside every page frame.
        leftMargin=MARGIN - 6,
        rightMargin=MARGIN - 6,
        topMargin=16 * mm - 6,
        bottomMargin=20 * mm - 6,
        title=f"{doc.title} {doc.number}",
        author=doc.company.name,
        creator="Ledgerax",
        lang=doc.language,
        invariant=1,
    )
    line = RULE if design.template == Template.CLASSIC else layout.accent
    template.build(layout.story(), canvasmaker=_numbered(doc, line))
    return out.getvalue()


def invoice_pdf(invoice: Invoice) -> bytes:
    """Make the PDF of a saved invoice or credit note.

    Args:
        invoice: The document.

    Returns:
        The file.
    """
    context = invoice_context(invoice)
    return render(context["doc"], context["design"])


def file_name(invoice: Invoice) -> str:
    """Name of the PDF file, in the document's language.

    Args:
        invoice: The document.

    Returns:
        E.g. ``Factuur-2026-0001.pdf``.
    """
    lang = invoice.language or invoice.contact.document_language
    kind = text(lang, "credit_note" if invoice.is_credit_note else "invoice")
    number = invoice.number or text(lang, "draft")
    return re.sub(r"[^\w.-]+", "-", f"{kind}-{number}") + ".pdf"
