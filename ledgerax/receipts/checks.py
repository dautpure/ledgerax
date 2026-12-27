"""Checks run on a receipt before it can be booked.

Errors block the *Book* button (a missing total, a duplicate nobody
confirmed); warnings are shown but don't block (VAT that is a cent off, a
quarter that is already final). Everything read with low certainty is
highlighted and must be confirmed.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Q, QuerySet

from ledgerax.books.models import VatPeriod
from ledgerax.core.money import money
from ledgerax.purchases.models import Bill, Expense
from ledgerax.receipts.models import Receipt

#: Fields read with less certainty than this are highlighted for checking.
LOW_CONFIDENCE = 0.85
#: How far apart two receipts may be dated and still count as the same one.
DUPLICATE_DAYS = 7
#: Difference allowed between the lines and the total (rounding per item).
TOTAL_TOLERANCE = Decimal("0.02")

_NL_VAT = re.compile(r"^NL\d{9}B\d{2}$")
_EU_VAT = re.compile(r"^[A-Z]{2}[0-9A-Z+*]{2,13}$")

#: Field labels for messages.
FIELD_LABELS = {
    "supplier": "supplier",
    "date": "date",
    "number": "number",
    "total": "total",
    "lines": "VAT lines",
}


@dataclass(frozen=True)
class Check:
    """One check result.

    Attributes:
        level: ``ok``, ``warn`` or ``error`` (blocks booking).
        code: Short key, e.g. ``duplicate``.
        message: What to show.
        link: URL of the other record, for duplicates.
    """

    level: str
    code: str
    message: str
    link: str = ""


def dec(value: Any) -> Decimal:
    """Read an amount stored as text in a receipt line.

    Args:
        value: Text, number or None.

    Returns:
        The amount, zero when empty or not a number.
    """
    try:
        return money(Decimal(str(value))) if value not in (None, "") else Decimal("0.00")
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def vat_number_ok(number: str) -> bool:
    """Whether a VAT number has a valid format (not checked in the EU register).

    Args:
        number: VAT number without spaces.

    Returns:
        True for a Dutch ``NL123456789B01`` or another EU-looking number.
    """
    number = number.replace(" ", "").replace(".", "").upper()
    if number.startswith("NL"):
        return bool(_NL_VAT.match(number))
    return bool(_EU_VAT.match(number))


def low_confidence_fields(receipt: Receipt) -> list[str]:
    """Fields the reader was unsure about.

    Args:
        receipt: The receipt.

    Returns:
        Keys of :data:`FIELD_LABELS` below :data:`LOW_CONFIDENCE`.
    """
    if receipt.read_method != Receipt.ReadMethod.AI:
        return []
    conf = receipt.confidence or {}
    return [k for k in FIELD_LABELS if float(conf.get(k, 1.0)) < LOW_CONFIDENCE]


def _same_bills(receipt: Receipt) -> QuerySet[Bill]:
    """Bills of the same supplier with the same invoice number, or amount and date.

    The number alone is enough: an invoice that comes in twice (typed in and
    mailed) is found even while its total or date is still unread. The supplier
    matches on VAT number or name.

    Args:
        receipt: The receipt.

    Returns:
        The bills, without the one booked from this receipt.
    """
    supplier = Q(pk__in=[])
    if receipt.supplier_name:
        supplier |= Q(contact__name__iexact=receipt.supplier_name.strip())
    if receipt.supplier_vat:
        supplier |= Q(contact__vat_number__iexact=receipt.supplier_vat.replace(" ", ""))
    same = Q(pk__in=[])
    if receipt.number:
        same |= Q(supplier_reference__iexact=receipt.number.strip())
    if receipt.total is not None and receipt.receipt_date:
        days = dt.timedelta(days=DUPLICATE_DAYS)
        window = (receipt.receipt_date - days, receipt.receipt_date + days)
        same |= Q(total=receipt.total, bill_date__range=window)
    bills = Bill.objects.filter(supplier & same, company=receipt.company)
    return bills.exclude(receipts=receipt)


def duplicates(receipt: Receipt) -> list[tuple[str, str]]:
    """Other receipts, expenses or bills that look like the same receipt.

    Args:
        receipt: The receipt.

    Returns:
        ``(description, url)`` pairs.
    """
    from django.urls import reverse

    out: list[tuple[str, str]] = []
    others = Receipt.objects.filter(company=receipt.company).exclude(pk=receipt.pk)
    others = others.exclude(status=Receipt.Status.REJECTED)
    same = Q(sha256=receipt.sha256) if receipt.sha256 else Q(pk__in=[])
    if receipt.supplier_name and receipt.total is not None and receipt.receipt_date:
        days = dt.timedelta(days=DUPLICATE_DAYS)
        same |= Q(
            supplier_name__iexact=receipt.supplier_name,
            total=receipt.total,
            receipt_date__range=(receipt.receipt_date - days, receipt.receipt_date + days),
        )
    if receipt.number and receipt.supplier_name:
        same |= Q(number=receipt.number, supplier_name__iexact=receipt.supplier_name)
    for other in others.filter(same)[:5]:
        why = "the same file" if other.sha256 == receipt.sha256 else "same supplier and amount"
        out.append((f"Receipt {other} ({why})", reverse("receipts:review", args=[other.pk])))
    if receipt.supplier_name and receipt.total is not None and receipt.receipt_date:
        days = dt.timedelta(days=DUPLICATE_DAYS)
        window = (receipt.receipt_date - days, receipt.receipt_date + days)
        expenses = Expense.objects.filter(
            company=receipt.company,
            merchant__iexact=receipt.supplier_name,
            gross_amount=receipt.total,
            date__range=window,
            reversal_entry__isnull=True,
        ).exclude(receipt=receipt)
        for e in expenses[:5]:
            out.append(
                (
                    f"Expense {e.merchant} {e.date:%d-%m-%Y}",
                    reverse("purchases:expense_detail", args=[e.pk]),
                )
            )
    for b in _same_bills(receipt)[:5]:
        out.append((f"Bill {b.supplier_reference}", reverse("purchases:bill_detail", args=[b.pk])))
    return out


def run(receipt: Receipt) -> list[Check]:
    """Run every check on a receipt.

    Args:
        receipt: The receipt, with its current (possibly corrected) details.

    Returns:
        The results, errors first.
    """
    out: list[Check] = []
    if not receipt.supplier_name:
        out.append(Check("error", "supplier", "Enter the supplier or shop."))
    if receipt.receipt_date is None:
        out.append(Check("error", "date", "Enter the date on the receipt."))
    if receipt.total is None:
        out.append(Check("error", "total", "Enter the total."))
    if receipt.currency and receipt.currency != "EUR":
        out.append(
            Check(
                "error",
                "currency",
                f"This receipt is in {receipt.currency}. Only euro receipts can be booked from "
                "the inbox; enter it as an expense with the euro amount from your bank.",
            )
        )
    lines = receipt.lines or []
    if not lines:
        out.append(Check("error", "lines", "Pick the cost account and the VAT rate."))
    for i, line in enumerate(lines, 1):
        if not line.get("account"):
            out.append(Check("error", "account", f"Line {i}: pick a cost account."))
        if not line.get("tax_rate"):
            out.append(Check("error", "tax_rate", f"Line {i}: pick a VAT rate."))
        net, vat, rate = dec(line.get("net")), dec(line.get("vat")), line.get("vat_rate")
        if rate not in (None, ""):
            expected = money(net * dec(rate) / 100)
            if abs(expected - vat) > max(Decimal("0.03"), abs(net) * Decimal("0.005")):
                out.append(
                    Check(
                        "warn",
                        "vat_math",
                        f"Line {i}: {rate}% of {net} is {expected}, the receipt says {vat}.",
                    )
                )
    if receipt.total is not None and lines:
        summed = sum((dec(ln.get("net")) + dec(ln.get("vat")) for ln in lines), Decimal("0.00"))
        if abs(summed - receipt.total) > TOTAL_TOLERANCE:
            out.append(
                Check(
                    "error",
                    "sum",
                    f"The lines add up to {summed}, the total is {receipt.total}. "
                    "Correct the lines or the total.",
                )
            )
        else:
            out.append(Check("ok", "sum", "Lines add up to the total."))
    if receipt.supplier_vat:
        if vat_number_ok(receipt.supplier_vat):
            out.append(
                Check(
                    "ok",
                    "vat_number",
                    "VAT number format is valid (not yet checked in the EU VIES register).",
                )
            )
        else:
            out.append(Check("warn", "vat_number", "The VAT number doesn't look valid."))
    if receipt.receipt_date:
        if receipt.receipt_date > dt.date.today():
            out.append(Check("warn", "future", "The date is in the future."))
        q = (receipt.receipt_date.month - 1) // 3 + 1
        period = VatPeriod.objects.filter(
            company=receipt.company, year=receipt.receipt_date.year, quarter=q
        ).first()
        if period is not None and period.is_final:
            out.append(
                Check(
                    "warn",
                    "period",
                    f"VAT quarter {period} is already final: the VAT goes into the next open "
                    "quarter.",
                )
            )
    found = duplicates(receipt)
    if found and not receipt.duplicate_ok:
        for label, url in found:
            out.append(
                Check(
                    "error",
                    "duplicate",
                    f"Possible duplicate: {label}. Reject this one, or press Not a duplicate.",
                    url,
                )
            )
    elif receipt.total is not None:
        out.append(Check("ok", "duplicate", "No duplicate found."))
    for key in low_confidence_fields(receipt):
        out.append(
            Check("warn", "confidence", f"Check the {FIELD_LABELS[key]}: it was hard to read.")
        )
    order = {"error": 0, "warn": 1, "ok": 2}
    return sorted(out, key=lambda c: order[c.level])


def can_book(results: list[Check]) -> bool:
    """Whether nothing blocks booking.

    Args:
        results: Output of :func:`run`.

    Returns:
        True when there are no errors.
    """
    return not any(c.level == "error" for c in results)
