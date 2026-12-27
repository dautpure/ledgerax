"""What goes on a printed sales document, independent of its design.

:class:`PrintDocument` holds a document's contents in the reader's language;
``templates/sales/print.html`` lays it out in the company's design
(:class:`~ledgerax.sales.models.InvoiceSettings`). Other sales documents can
use the same page by building their own :class:`PrintDocument` and passing it
through :func:`print_context`.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine, InvoiceSettings
from ledgerax.sales.payment_qr import PaymentQr, is_valid_iban, payment_qr, transfer_qr
from ledgerax.sales.services import VatLine, vat_breakdown
from ledgerax.sales.texts import country_name, format_amount, format_date, text, texts, vat_note
from ledgerax.tenancy.models import Company


@dataclass
class PrintDocument:
    """The contents of one printed document.

    Attributes:
        language: ``nl`` or ``en``.
        title: Document type in that language, e.g. "Factuur".
        number: Document number, or the word for draft.
        company: The seller.
        contact: The customer.
        details: Label and value rows beside the address (dates, references).
        lines: Document lines.
        vat_rows: VAT per rate.
        subtotal: Total excluding VAT.
        total: Total including VAT, negative on a credit note.
        remarks: Texts under the totals, such as the reverse charge remark.
        notes: The user's own text on this document.
        warning: Banner above the document, e.g. that it is a draft.
        qr: Payment QR code, if the document can be paid with one.
        due: Formatted due date for the payment block.
        payment_line: Payment request in words, used when there is no QR code.
    """

    language: str
    title: str
    number: str
    company: Company
    contact: Contact
    details: list[tuple[str, str]]
    lines: list[InvoiceLine]
    vat_rows: list[VatLine]
    subtotal: Decimal
    total: Decimal
    remarks: list[str] = field(default_factory=list)
    notes: str = ""
    warning: str = ""
    qr: PaymentQr | None = None
    due: str = ""
    payment_line: str = ""

    @property
    def is_abroad(self) -> bool:
        """True when the customer is outside the Netherlands."""
        return self.contact.country != "NL"

    @property
    def contact_address(self) -> list[str]:
        """The customer's address lines, with the country written out when abroad."""
        c = self.contact
        city = " ".join(p for p in (c.postal_code, c.city) if p)
        country = country_name(c.country, self.language) if self.is_abroad else ""
        return [p for p in (c.address_line, city, country) if p]

    @property
    def company_address(self) -> list[str]:
        """The seller's address lines, with the country for a customer abroad."""
        c = self.company
        city = " ".join(p for p in (c.postal_code, c.city) if p)
        country = country_name("NL", self.language) if self.is_abroad and city else ""
        return [p for p in (c.address_line, city, country) if p]


def settings_for(company: Company) -> InvoiceSettings:
    """A company's invoice design, or the defaults when it never saved one.

    Args:
        company: The company.

    Returns:
        The saved settings, or a new unsaved object with the defaults.
    """
    return InvoiceSettings.objects.filter(company=company).first() or InvoiceSettings(
        account_id=company.account_id, company=company
    )


def _payment_line(invoice: Invoice, company: Company, language: str) -> str:
    """The sentence that asks for payment.

    Args:
        invoice: The invoice.
        company: The seller.
        language: ``nl`` or ``en``.

    Returns:
        The sentence, with the due date and IBAN when they are known.
    """
    due = account = ""
    if invoice.due_date:
        due = text(language, "please_pay_due").format(date=format_date(invoice.due_date, language))
    if company.iban:
        account = text(language, "please_pay_account").format(iban=company.iban, name=company.name)
    return text(language, "please_pay").format(
        amount=format_amount(invoice.total, language),
        due=due,
        account=account,
        number=invoice.number or text(language, "the_number"),
    )


def document_for(
    invoice: Invoice, lines: list[InvoiceLine], *, qr: PaymentQr | None = None
) -> PrintDocument:
    """Lay out an invoice or credit note.

    Args:
        invoice: The document; may be unsaved (the design preview).
        lines: Its lines.
        qr: Its payment QR code, if any.

    Returns:
        The contents to print.
    """
    lang = invoice.language or invoice.contact.document_language
    company = invoice.company
    credit = invoice.is_credit_note
    details = [(text(lang, "invoice_date"), format_date(invoice.issue_date, lang))]
    due = ""
    if invoice.due_date and not credit:
        due = format_date(invoice.due_date, lang)
        days = (invoice.due_date - invoice.issue_date).days
        if days > 0:
            term = text(lang, "day") if days == 1 else text(lang, "days").format(n=days)
            details.append((text(lang, "payment_term"), term))
        details.append((text(lang, "due_date"), due))
    if invoice.reference:
        details.append((text(lang, "your_reference"), invoice.reference))
    if invoice.credited_invoice:
        details.append((text(lang, "credits_invoice"), invoice.credited_invoice.number))
    rows = vat_breakdown(lines)
    return PrintDocument(
        language=lang,
        title=text(lang, "credit_note" if credit else "invoice"),
        number=invoice.number or text(lang, "draft"),
        company=company,
        contact=invoice.contact,
        details=details,
        lines=lines,
        vat_rows=rows,
        subtotal=invoice.subtotal * invoice.sign,
        total=invoice.signed_total,
        remarks=list(dict.fromkeys(vat_note(r.note, lang) for r in rows if r.note)),
        notes=invoice.notes,
        warning=text(lang, "draft_note") if invoice.is_draft else "",
        qr=qr,
        due=due,
        payment_line="" if credit else _payment_line(invoice, company, lang),
    )


def print_context(doc: PrintDocument, design: InvoiceSettings) -> dict[str, Any]:
    """Template context for ``sales/print.html``.

    Args:
        doc: What to print.
        design: How to print it.

    Returns:
        The context.
    """
    return {
        "doc": doc,
        "design": design,
        "t": texts(doc.language),
        "lang": doc.language,
        "footer": design.footer(doc.language),
    }


def invoice_context(invoice: Invoice) -> dict[str, Any]:
    """Template context for printing a saved invoice or credit note.

    Args:
        invoice: The document.

    Returns:
        The context for ``sales/print.html``.
    """
    lines = list(invoice.lines.select_related("tax_rate"))
    doc = document_for(invoice, lines, qr=payment_qr(invoice))
    return print_context(doc, settings_for(invoice.company))


def sample_context(design: InvoiceSettings, language: str) -> dict[str, Any]:
    """Template context for the design preview: a made-up invoice, nothing is saved.

    Args:
        design: The design to show, possibly with unsaved changes.
        language: ``nl`` or ``en``.

    Returns:
        The context for ``sales/print.html``.
    """
    company = design.company
    today = dt.date.today()
    dutch = language == "nl"
    contact = Contact(
        name="Voorbeeld Klant B.V." if dutch else "Sample Client Ltd",
        address_line="Keizersgracht 1" if dutch else "1 Sample Street",
        postal_code="1015 CC" if dutch else "D02 X285",
        city="Amsterdam" if dutch else "Dublin",
        country="NL" if dutch else "IE",
        vat_number="" if dutch else "IE1234567X",
        payment_terms_days=design.default_payment_days,
    )
    rows = (
        [("Advies en ontwerp", "24", "95.00"), ("Workshop, halve dag", "1", "450.00")]
        if dutch
        else [("Consulting and design", "24", "95.00"), ("Workshop, half day", "1", "450.00")]
    )
    lines = [
        InvoiceLine(
            description=description,
            quantity=Decimal(quantity),
            unit_price=Decimal(price),
            net_amount=Decimal(quantity) * Decimal(price),
            vat_code="S21" if dutch else "SEU",
        )
        for description, quantity, price in rows
    ]
    vat_rows = vat_breakdown(lines)
    subtotal = sum((r.base for r in vat_rows), Decimal("0.00"))
    vat = sum((r.vat for r in vat_rows), Decimal("0.00"))
    invoice = Invoice(
        company=company,
        contact=contact,
        number=f"{today.year}-0042",
        status=Invoice.Status.OPEN,
        issue_date=today,
        due_date=contact.due_date_for(today),
        reference="PO-1001",
        language=language,
        subtotal=subtotal,
        vat_total=vat,
        total=subtotal + vat,
    )
    qr = None
    if is_valid_iban(company.iban):
        # The code itself holds one cent, in case someone does scan the sample.
        code = transfer_qr(company, Decimal("0.01"), "VOORBEELD / SAMPLE").code
        qr = PaymentQr(code, invoice.total, invoice.number)
    return print_context(document_for(invoice, lines, qr=qr), design)
