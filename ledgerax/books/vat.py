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
    SALES_OTHER = "SOT", "Other rate (overige tarieven)"
    SALES_ZERO = "S0", "0% (zero rate)"
    SALES_REVERSE_NL = "SRC", "Reverse charge, Netherlands (btw verlegd)"
    SALES_EU = "SEU", "Service to an EU business, reverse charge (ICP)"
    SALES_EU_GOODS = "SEG", "Goods to an EU business, 0% (ICP)"
    SALES_NON_EU_SERVICE = "SNE", "Service taxed outside the EU (not on the return)"
    SALES_KOR = "SKR", "KOR small business exemption"
    SALES_OSS_SERVICE = "SOS", "EU consumer, digital service at their country's rate (OSS)"
    SALES_OSS_GOODS = "SOG", "EU consumer, goods at their country's rate (OSS)"
    SALES_EXPORT = "SEX", "Export outside the EU"
    SALES_EXEMPT = "SVR", "Exempt (vrijgesteld)"
    SALES_UNITY = "SFE", "Within a VAT unity, no VAT (fiscale eenheid btw)"
    # Purchases
    PURCHASE_HIGH = "P21", "21% input VAT"
    PURCHASE_LOW = "P9", "9% input VAT"
    PURCHASE_NONE = "P0", "No VAT"
    PURCHASE_REVERSE_NL = "PRC", "Reverse charge received, Netherlands (21%)"
    PURCHASE_EU = "PEU", "Purchase from EU business, reverse charge (21%)"
    PURCHASE_NON_EU = "PIM", "Service from outside the EU, reverse charge (21%)"
    # Corrections
    PRIVATE_USE = "SPU", "Private use correction (privégebruik, box 1d)"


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
_UNITY_NOTE = "No VAT: supply within a VAT unity (fiscale eenheid btw)."
_EU_NOTE = "VAT reverse-charged, intra-Community supply (art. 196 VAT Directive)."
_EU_GOODS_NOTE = "0% VAT: intra-Community supply of goods (art. 138 VAT Directive)."
_NON_EU_NOTE = "No Dutch VAT: service taxed outside the EU."
_KOR_NOTE = (
    "VAT exempt under the small business scheme (KOR): "
    "vrijgesteld van btw op grond van artikel 25 Wet OB."
)

RULES: dict[str, VatRule] = {
    r.code.value: r
    for r in (
        VatRule(VatCode.SALES_HIGH, Decimal(21), "sales", box="1a"),
        VatRule(VatCode.SALES_LOW, Decimal(9), "sales", box="1b"),
        VatRule(VatCode.SALES_OTHER, Decimal(0), "sales", box="1c"),
        VatRule(VatCode.SALES_ZERO, Decimal(0), "sales", box="1e"),
        VatRule(VatCode.SALES_REVERSE_NL, Decimal(0), "sales", True, "1e", _RC_NOTE),
        VatRule(VatCode.SALES_EU, Decimal(0), "sales", True, "3b", _EU_NOTE),
        VatRule(VatCode.SALES_EU_GOODS, Decimal(0), "sales", box="3b", invoice_note=_EU_GOODS_NOTE),
        # The place of supply is abroad or the KOR exempts it: no return box.
        VatRule(VatCode.SALES_NON_EU_SERVICE, Decimal(0), "sales", invoice_note=_NON_EU_NOTE),
        VatRule(VatCode.SALES_KOR, Decimal(0), "sales", invoice_note=_KOR_NOTE),
        # VAT of another EU country: reported in the OSS return, never in the Dutch one.
        VatRule(VatCode.SALES_OSS_SERVICE, Decimal(0), "sales"),
        VatRule(VatCode.SALES_OSS_GOODS, Decimal(0), "sales"),
        VatRule(VatCode.SALES_EXPORT, Decimal(0), "sales", box="3a"),
        VatRule(VatCode.SALES_EXEMPT, Decimal(0), "sales", invoice_note="VAT exempt."),
        VatRule(VatCode.SALES_UNITY, Decimal(0), "sales", invoice_note=_UNITY_NOTE),
        VatRule(VatCode.PURCHASE_HIGH, Decimal(21), "purchase", box="5b"),
        VatRule(VatCode.PURCHASE_LOW, Decimal(9), "purchase", box="5b"),
        VatRule(VatCode.PURCHASE_NONE, Decimal(0), "purchase"),
        VatRule(VatCode.PURCHASE_REVERSE_NL, Decimal(21), "purchase", True, "2a"),
        VatRule(VatCode.PURCHASE_EU, Decimal(21), "purchase", True, "4b"),
        VatRule(VatCode.PURCHASE_NON_EU, Decimal(21), "purchase", True, "4a"),
        # VAT owed on private use of business assets, e.g. the yearly 2.7% of
        # a car's list price. Booked by the year-end private use correction,
        # never offered on invoices or bills.
        VatRule(VatCode.PRIVATE_USE, Decimal(21), "correction", box="1d"),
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


#: Codes whose rate the user sets (custom rates). All other codes with a 0%
#: rule are zero-rated, exempt or reverse-charged and must stay at 0%.
VARIABLE_RATE_CODES = frozenset(
    {
        VatCode.SALES_OTHER.value,
        VatCode.SALES_OSS_SERVICE.value,
        VatCode.SALES_OSS_GOODS.value,
    }
)

#: Sales to EU businesses, reported in box 3b and on the ICP listing.
ICP_CODES = frozenset({VatCode.SALES_EU.value, VatCode.SALES_EU_GOODS.value})
#: Sales at another EU country's rate, reported in the one-stop-shop (OSS) return.
OSS_CODES = frozenset({VatCode.SALES_OSS_SERVICE.value, VatCode.SALES_OSS_GOODS.value})
#: Purchases on which the buyer declares the VAT.
REVERSE_PURCHASE_CODES = frozenset(
    c for c, r in RULES.items() if r.side == "purchase" and r.reverse_charge
)

#: Codes offered as a starting set of tax rates for every company.
DEFAULT_RATE_CODES = [c.value for c in VatCode if c.value not in VARIABLE_RATE_CODES]


def requires_zero_rate(code: str) -> bool:
    """Tell whether a VAT treatment must use a 0% rate.

    Zero-rated, exempt and export supplies, and reverse-charged sales, never
    carry VAT on the document. Reverse-charged purchases do: you declare and
    deduct it yourself, so they need a positive rate.

    Args:
        code: A :class:`VatCode` value.

    Returns:
        True if the only valid rate is 0%.
    """
    r = RULES[code]
    if code in VARIABLE_RATE_CODES:
        return False
    return r.rate == 0


def vat_account_key(code: str) -> str:
    """System key of the ledger account that holds VAT payable for a sales code.

    Args:
        code: A sales :class:`VatCode` value.

    Returns:
        ``vat_low`` for the low rate, ``vat_other`` for other rates,
        ``vat_oss`` for another EU country's VAT, else ``vat_high``.
    """
    if code in OSS_CODES:
        return "vat_oss"
    if code == VatCode.SALES_LOW.value:
        return "vat_low"
    if code == VatCode.SALES_OTHER.value:
        return "vat_other"
    return "vat_high"


def side_codes(side: str) -> list[str]:
    """VAT codes of one side.

    Args:
        side: ``"sales"`` or ``"purchase"``.

    Returns:
        The codes in form order.
    """
    return [c.value for c in VatCode if RULES[c.value].side == side]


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
