"""What a reader found on a receipt, before anyone checked it."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from ledgerax.core.money import money


@dataclass
class ReadLine:
    """One VAT line on a receipt.

    Attributes:
        description: What was bought.
        vat_rate: VAT percentage (21, 9 or 0), None when not shown.
        net: Amount excluding VAT.
        vat: VAT amount.
    """

    description: str
    vat_rate: Decimal | None
    net: Decimal
    vat: Decimal


@dataclass
class Extraction:
    """The details read from a receipt or invoice.

    Attributes:
        method: ``einvoice`` or ``ai``.
        document_type: ``receipt`` (paid at once) or ``invoice`` (pay later).
        supplier_name: Shop or supplier.
        supplier_vat: VAT number.
        supplier_kvk: KvK number.
        supplier_iban: IBAN to pay to.
        number: Receipt or invoice number.
        date: Date on the document.
        due_date: Payment deadline.
        currency: ISO currency code.
        total: Total including VAT.
        card_last4: Last four digits of the card used.
        lines: VAT lines.
        confidence: Per-field certainty from 0 to 1 (1 for e-invoices).
        note: Warning to show with the details, e.g. that it may not be a receipt.
    """

    method: str
    document_type: str = "receipt"
    supplier_name: str = ""
    supplier_vat: str = ""
    supplier_kvk: str = ""
    supplier_iban: str = ""
    number: str = ""
    date: dt.date | None = None
    due_date: dt.date | None = None
    currency: str = "EUR"
    total: Decimal | None = None
    card_last4: str = ""
    lines: list[ReadLine] = field(default_factory=list)
    confidence: dict[str, float] = field(default_factory=dict)
    note: str = ""


def to_decimal(value: Any) -> Decimal | None:
    """Turn a number as read ("12,50", "€ 1.250,00", 12.5) into money.

    Args:
        value: Text or number.

    Returns:
        The amount rounded to cents, or None if it isn't a number.
    """
    if value is None or value == "":
        return None
    text = str(value).strip().replace("€", "").replace("EUR", "").replace(" ", "")
    if "," in text and "." in text:
        # The last separator is the decimal one: 1.250,00 or 1,250.00.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return money(Decimal(text))
    except (InvalidOperation, ValueError):
        return None


def to_date(value: Any) -> dt.date | None:
    """Turn a date as read (``2026-12-19`` or ``19-12-2026``) into a date.

    Args:
        value: Text.

    Returns:
        The date, or None.
    """
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None
