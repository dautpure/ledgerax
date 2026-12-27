"""Check the shape of EU VAT numbers, as the ICP listing needs them.

A right shape doesn't prove that the number is active: that is what the
European Commission's VIES service is for (:data:`VIES_URL`).
"""

from __future__ import annotations

import re

from ledgerax.vatschemes.eu_rates import vat_prefix

VIES_URL = "https://ec.europa.eu/taxation_customs/vies/"

#: Shape of the number after the country prefix.
_SHAPES = {
    "AT": r"U\d{8}",
    "BE": r"[01]?\d{9}",
    "BG": r"\d{9,10}",
    "CY": r"\d{8}[A-Z]",
    "CZ": r"\d{8,10}",
    "DE": r"\d{9}",
    "DK": r"\d{8}",
    "EE": r"\d{9}",
    "EL": r"\d{9}",
    "ES": r"[A-Z0-9]\d{7}[A-Z0-9]",
    "FI": r"\d{8}",
    "FR": r"[A-Z0-9]{2}\d{9}",
    "HR": r"\d{11}",
    "HU": r"\d{8}",
    "IE": r"\d[A-Z0-9+*]\d{5}[A-Z]{1,2}",
    "IT": r"\d{11}",
    "LT": r"(\d{9}|\d{12})",
    "LU": r"\d{8}",
    "LV": r"\d{11}",
    "MT": r"\d{8}",
    "PL": r"\d{10}",
    "PT": r"\d{9}",
    "RO": r"\d{2,10}",
    "SE": r"\d{12}",
    "SI": r"\d{8}",
    "SK": r"\d{10}",
}


def clean_vat_id(value: str) -> str:
    """Bring a VAT number to its bare form.

    Args:
        value: As typed, e.g. ``"de 123.456.789"``.

    Returns:
        Upper case without spaces, dots and dashes.
    """
    return re.sub(r"[\s.\-]", "", value or "").upper()


def vat_id_problem(country: str, vat_number: str) -> str:
    """Say what is wrong with an EU customer's VAT number.

    Args:
        country: The customer's ISO country code.
        vat_number: The VAT number.

    Returns:
        A sentence for the user, or ``""`` when the shape is right.
    """
    number = clean_vat_id(vat_number)
    prefix = vat_prefix(country)
    if not number:
        return "The VAT number is missing."
    shape = _SHAPES.get(prefix)
    if shape is None:
        return f"{country} is not another EU country."
    if not number.startswith(prefix):
        return f"The VAT number {number} should start with {prefix}."
    if not re.fullmatch(shape, number[2:]):
        return f"{number} is not a valid {prefix} VAT number."
    return ""
