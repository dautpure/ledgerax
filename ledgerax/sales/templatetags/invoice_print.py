"""Filters for printed documents, which follow the document's language and not the app's."""

from __future__ import annotations

from decimal import Decimal

from django import template

from ledgerax.sales.layout import PrintDocument
from ledgerax.sales.services import VatLine
from ledgerax.sales.texts import format_amount, format_number, text

register = template.Library()


@register.filter
def amount(value: Decimal, language: str) -> str:
    """Format euros in the document's language.

    Args:
        value: The amount.
        language: ``nl`` or ``en``.

    Returns:
        E.g. ``€ 1.250,00`` or ``€ 1,250.00``.
    """
    return format_amount(value, language)


@register.filter
def number(value: Decimal, language: str) -> str:
    """Format a quantity or percentage in the document's language.

    Args:
        value: The number.
        language: ``nl`` or ``en``.

    Returns:
        E.g. ``7,5`` or ``7.5``.
    """
    return format_number(value, language)


@register.filter
def vat_label(row: VatLine, language: str) -> str:
    """Label of a VAT row in the totals.

    Args:
        row: The VAT of one rate.
        language: ``nl`` or ``en``.

    Returns:
        E.g. ``Btw 21% over € 100,00``.
    """
    return text(language, "vat_over").format(
        rate=format_number(row.rate, language), base=format_amount(row.base, language)
    )


@register.filter
def qr_label(doc: PrintDocument) -> str:
    """Description of the payment QR code for screen readers.

    Args:
        doc: A document with a QR code.

    Returns:
        E.g. ``QR-code om € 100,00 te betalen``.
    """
    amount_text = format_amount(doc.qr.amount, doc.language) if doc.qr else ""
    return text(doc.language, "qr_label").format(amount=amount_text)
