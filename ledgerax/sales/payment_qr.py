"""Payment QR code for sales invoices.

The code follows the European Payments Council standard (EPC069-12, version
002): plain text with the seller's name and IBAN, the amount in euros and a
payment description. A bank app that supports it opens a filled-in transfer
from the customer's own account. There is no payment provider in between, so
it costs nothing and Ledgerax learns about the payment only from the bank
statement. The description is the bare invoice number because that is what
bank matching looks for.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import segno
from django.utils.safestring import SafeString, mark_safe
from segno import helpers

from ledgerax.bank.csv_import import looks_like_iban, normalise_iban
from ledgerax.bank.services import invoice_open_amount
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company

#: Longest beneficiary name the standard allows.
MAX_NAME = 70
#: Highest amount the standard allows.
MAX_AMOUNT = Decimal("999999999.99")
#: Character set number for UTF-8 in the standard.
UTF_8 = 1


@dataclass(frozen=True)
class PaymentQr:
    """What the customer pays, and the QR code that fills it in.

    Attributes:
        code: The QR code.
        amount: The amount in the code: what is still open on the invoice.
        reference: The payment description in the code (the invoice number).
    """

    code: segno.QRCode
    amount: Decimal
    reference: str

    @property
    def svg(self) -> SafeString:
        """Inline SVG with the white margin scanners need; scales to its container."""
        # Safe: segno draws only the module path, none of the invoice text.
        return mark_safe(  # noqa: S308
            self.code.svg_inline(omitsize=True, border=4, dark="#000", light="#fff")
        )


def is_valid_iban(value: str) -> bool:
    """Check an IBAN's shape and check digits (ISO 13616, modulo 97).

    Args:
        value: An IBAN, with or without spaces.

    Returns:
        False for an empty or mistyped IBAN.
    """
    iban = normalise_iban(value)
    if not looks_like_iban(iban):
        return False
    return int("".join(str(int(char, 36)) for char in iban[4:] + iban[:4])) % 97 == 1


def awaits_payment(invoice: Invoice) -> bool:
    """Tell whether a customer still has to pay this document.

    Args:
        invoice: An invoice or credit note.

    Returns:
        True for a final, unpaid invoice; False for drafts, credit notes and
        settled invoices.
    """
    return invoice.status == Invoice.Status.OPEN and not invoice.is_credit_note


def epc_qr(name: str, iban: str, amount: Decimal, reference: str) -> PaymentQr:
    """Make the QR code of a transfer to a valid IBAN.

    Args:
        name: Who receives the money.
        iban: Their account.
        amount: What to pay.
        reference: The payment description.

    Returns:
        The QR code.
    """
    code = helpers.make_epc_qr(
        name=" ".join(name.split())[:MAX_NAME],
        iban=normalise_iban(iban),
        amount=amount,
        text=reference,
        encoding=UTF_8,
    )
    return PaymentQr(code, amount, reference)


def transfer_qr(company: Company, amount: Decimal, reference: str) -> PaymentQr:
    """Make the QR code of a transfer to a company with a valid IBAN.

    Args:
        company: Who receives the money.
        amount: What to pay.
        reference: The payment description.

    Returns:
        The QR code.
    """
    return epc_qr(company.name, company.iban, amount, reference)


def payment_qr(invoice: Invoice) -> PaymentQr | None:
    """Build the payment QR code of an invoice.

    Args:
        invoice: The invoice.

    Returns:
        The QR code for the open amount, or None when there is nothing to pay
        or the company has no valid IBAN. A wrong code is worse than none.
    """
    company = invoice.company
    if not awaits_payment(invoice) or not is_valid_iban(company.iban):
        return None
    amount = invoice_open_amount(invoice)
    if not 0 < amount <= MAX_AMOUNT:
        return None
    return transfer_qr(company, amount, invoice.number)
