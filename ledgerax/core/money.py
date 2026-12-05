"""Money helpers: every amount is a ``Decimal`` rounded to whole cents.

Amounts are rounded with ``ROUND_HALF_UP`` only where Dutch rules call for a
rounded figure: an invoice line total, a VAT amount and a document total.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def money(value: Decimal | int | str) -> Decimal:
    """Round an amount to cents, half up (``2.345`` becomes ``2.35``).

    Args:
        value: A Decimal, int or numeric string. Floats are refused so binary
            rounding errors never reach the books.

    Returns:
        The amount with exactly two decimal places.

    Raises:
        TypeError: If ``value`` is a float.
    """
    if isinstance(value, float):
        raise TypeError("Use Decimal for money, never float")
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def vat_on_net(net: Decimal, rate: Decimal) -> Decimal:
    """Return the VAT on a net amount, rounded to cents.

    Args:
        net: Amount excluding VAT.
        rate: VAT rate in percent, e.g. ``Decimal("21")``.

    Returns:
        ``net * rate / 100`` rounded half up.
    """
    return money(net * rate / Decimal(100))


def vat_in_gross(gross: Decimal, rate: Decimal) -> Decimal:
    """Return the VAT contained in a gross amount (a receipt total), rounded to cents.

    Args:
        gross: Amount including VAT.
        rate: VAT rate in percent.

    Returns:
        ``gross * rate / (100 + rate)`` rounded half up.
    """
    return money(gross * rate / (Decimal(100) + rate))
