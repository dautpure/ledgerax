"""Dutch VAT (btw) codes used on invoice, bill, expense and ledger lines.

Each code knows its rate, whether VAT is reverse-charged (verlegd), and the
box (rubriek) of the Dutch VAT return it feeds, so the VAT return in phase 3
can be added up from posted ledger lines alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db import models


class VatCode(models.TextChoices):
    """VAT treatments. Values are stored on lines; labels are shown in forms."""

    # Sales
    SALES_HIGH = "S21", "21% (high rate)"
    SALES_LOW = "S9", "9% (low rate)"
    SALES_ZERO = "S0", "0% (zero rate)"
    SALES_REVERSE_NL = "SRC", "Reverse charge, Netherlands (btw verlegd)"
    SALES_EU = "SEU", "Intra-EU supply, reverse charge (ICP)"
    SALES_EXPORT = "SEX", "Export outside the EU"
    SALES_EXEMPT = "SVR", "Exempt (vrijgesteld)"
    # Purchases
    PURCHASE_HIGH = "P21", "21% input VAT"
    PURCHASE_LOW = "P9", "9% input VAT"
    PURCHASE_NONE = "P0", "No VAT"
    PURCHASE_REVERSE_NL = "PRC", "Reverse charge received, Netherlands (21%)"
    PURCHASE_EU = "PEU", "Purchase from EU business, reverse charge (21%)"
    PURCHASE_NON_EU = "PIM", "Service from outside the EU, reverse charge (21%)"


@dataclass(frozen=True)
class VatRule:
    """How one VAT code behaves.

    Attributes:
        code: The :class:`VatCode`.
        rate: Rate in percent that applies to the net amount.
        side: ``"sales"`` or ``"purchase"``.
        reverse_charge: True when the buyer accounts for the VAT (btw verlegd).
        box: VAT return box (rubriek) for the turnover or purchase amount.
        invoice_note: Mandatory text on the invoice, if any.
    """

    code: VatCode
    rate: Decimal
    side: str
    reverse_charge: bool = False
    box: str = ""
    invoice_note: str = ""

    @property
    def charges_vat(self) -> bool:
        """True if the document itself carries a VAT amount payable to the seller."""
        return self.rate > 0 and not self.reverse_charge


_RC_NOTE = "VAT reverse-charged (btw verlegd)."
_EU_NOTE = "VAT reverse-charged, intra-Community supply (art. 196 VAT Directive)."

RULES: dict[str, VatRule] = {
    r.code.value: r
    for r in (
        VatRule(VatCode.SALES_HIGH, Decimal(21), "sales", box="1a"),
        VatRule(VatCode.SALES_LOW, Decimal(9), "sales", box="1b"),
        VatRule(VatCode.SALES_ZERO, Decimal(0), "sales", box="1e"),
        VatRule(VatCode.SALES_REVERSE_NL, Decimal(0), "sales", True, "1e", _RC_NOTE),
        VatRule(VatCode.SALES_EU, Decimal(0), "sales", True, "3b", _EU_NOTE),
        VatRule(VatCode.SALES_EXPORT, Decimal(0), "sales", box="3a"),
        VatRule(VatCode.SALES_EXEMPT, Decimal(0), "sales", invoice_note="VAT exempt."),
        VatRule(VatCode.PURCHASE_HIGH, Decimal(21), "purchase", box="5b"),
        VatRule(VatCode.PURCHASE_LOW, Decimal(9), "purchase", box="5b"),
        VatRule(VatCode.PURCHASE_NONE, Decimal(0), "purchase"),
        VatRule(VatCode.PURCHASE_REVERSE_NL, Decimal(21), "purchase", True, "2a"),
        VatRule(VatCode.PURCHASE_EU, Decimal(21), "purchase", True, "4b"),
        VatRule(VatCode.PURCHASE_NON_EU, Decimal(21), "purchase", True, "4a"),
    )
}

#: Codes offered on sales documents, in form order.
SALES_CODES = [(c.value, c.label) for c in VatCode if RULES[c.value].side == "sales"]
#: Codes offered on purchase documents, in form order.
PURCHASE_CODES = [(c.value, c.label) for c in VatCode if RULES[c.value].side == "purchase"]

#: EU member states other than the Netherlands (ISO 3166-1 alpha-2).
EU_COUNTRIES = frozenset(
    [
        "AT",
        "BE",
        "BG",
        "CY",
        "CZ",
        "DE",
        "DK",
        "EE",
        "ES",
        "FI",
        "FR",
        "GR",
        "HR",
        "HU",
        "IE",
        "IT",
        "LT",
        "LU",
        "LV",
        "MT",
        "PL",
        "PT",
        "RO",
        "SE",
        "SI",
        "SK",
    ]
)


def rule(code: str) -> VatRule:
    """Look up the rule for a VAT code.

    Args:
        code: A :class:`VatCode` value such as ``"S21"``.

    Returns:
        The matching rule.

    Raises:
        KeyError: If the code is unknown.
    """
    return RULES[code]


def default_sales_code(country: str, has_vat_number: bool) -> str:
    """Suggest the sales VAT code for a customer.

    Args:
        country: Customer country code, e.g. ``"NL"`` or ``"DE"``.
        has_vat_number: Whether the customer gave a VAT number (a business).

    Returns:
        ``S21`` for Dutch customers and EU consumers, ``SEU`` for EU
        businesses, ``SEX`` for customers outside the EU.
    """
    country = (country or "NL").upper()
    if country == "NL":
        return VatCode.SALES_HIGH.value
    if country in EU_COUNTRIES:
        return VatCode.SALES_EU.value if has_vat_number else VatCode.SALES_HIGH.value
    return VatCode.SALES_EXPORT.value


def default_purchase_code(country: str) -> str:
    """Suggest the purchase VAT code for a supplier.

    Args:
        country: Supplier country code.

    Returns:
        ``P21`` for Dutch suppliers, ``PEU`` for EU and ``PIM`` for others.
    """
    country = (country or "NL").upper()
    if country == "NL":
        return VatCode.PURCHASE_HIGH.value
    if country in EU_COUNTRIES:
        return VatCode.PURCHASE_EU.value
    return VatCode.PURCHASE_NON_EU.value
