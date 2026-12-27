"""The tax-free amount per business kilometre with a private vehicle.

Source: Belastingdienst, "Zakelijk gebruik privévervoermiddel". The amount
went from € 0.23 to € 0.25 in June 2026, with effect from 1 January 2026.
It covers everything: fuel, insurance, parking and tolls can't be deducted
on top. Add a year to :data:`KM_RATES` when its amount is known; a later year
without a known amount uses the latest one and the screen says so.
"""

from __future__ import annotations

from decimal import Decimal

#: Amount per kilometre by calendar year.
KM_RATES: dict[int, Decimal] = {
    2024: Decimal("0.23"),
    2025: Decimal("0.23"),
    2026: Decimal("0.25"),
    2027: Decimal("0.25"),
}

#: Private kilometres a year up to which a business car has no private-use addition.
PRIVATE_KM_LIMIT = 500


def km_rate(year: int) -> tuple[Decimal, bool]:
    """The amount per kilometre of a year.

    Args:
        year: Calendar year.

    Returns:
        ``(amount, known)``; ``known`` is False when the nearest known year stands in.
    """
    if year in KM_RATES:
        return KM_RATES[year], True
    nearest = max((y for y in KM_RATES if y <= year), default=min(KM_RATES))
    return KM_RATES[nearest], False
