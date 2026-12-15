"""The small-investment deduction (kleinschaligheidsinvesteringsaftrek, KIA).

A business that invests a modest total in business assets in a year may
deduct part of it from its profit, in income tax and in Vpb alike. Only
assets of at least EUR 450 each count, and not passenger cars, homes or
land. The deduction depends on the total invested in the year:

* nothing up to the lower limit;
* 28% of the total up to the first ceiling;
* a fixed amount up to the second ceiling;
* that fixed amount, reduced by 7.56% of the excess, up to the upper limit;
* nothing above it.

Amounts per year are in :data:`TABLES`; a later year without known amounts
uses the latest known ones (and the screen says so).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ledgerax.core.money import ZERO, money

#: Assets below this price never count.
MINIMUM_PER_ASSET = Decimal(450)


@dataclass(frozen=True)
class KiaTable:
    """The KIA amounts of one year.

    Attributes:
        lower: Total investment needed before any deduction (more than this).
        first: Up to here the deduction is :attr:`rate` of the total.
        fixed: Fixed deduction between :attr:`first` and :attr:`second`.
        second: From here the fixed amount is reduced.
        upper: Above this nothing is deducted.
        rate: Share of the investment deducted in the first band.
        reduction: Share of the excess over :attr:`second` taken off the fixed amount.
    """

    lower: Decimal
    first: Decimal
    fixed: Decimal
    second: Decimal
    upper: Decimal
    rate: Decimal = Decimal("0.28")
    reduction: Decimal = Decimal("0.0756")

    def deduction(self, invested: Decimal) -> Decimal:
        """The deduction for a year's total qualifying investment.

        Args:
            invested: Sum of the qualifying assets bought in the year.

        Returns:
            The deduction, rounded to cents.
        """
        if invested <= self.lower or invested > self.upper:
            return ZERO
        if invested <= self.first:
            return money(invested * self.rate)
        if invested <= self.second:
            return money(self.fixed)
        return money(max(self.fixed - (invested - self.second) * self.reduction, ZERO))


#: Known tables per year (Belastingdienst; 2026 from the Belastingplan 2026).
TABLES: dict[int, KiaTable] = {
    2025: KiaTable(Decimal(2900), Decimal(70602), Decimal(19769), Decimal(130744), Decimal(392230)),
    2026: KiaTable(Decimal(2900), Decimal(71683), Decimal(20072), Decimal(132746), Decimal(398236)),
}


def table_for(year: int) -> tuple[KiaTable, bool]:
    """The KIA amounts of a year.

    Args:
        year: Calendar year of the investments.

    Returns:
        ``(table, known)``; ``known`` is False when the latest known year stands in.
    """
    if year in TABLES:
        return TABLES[year], True
    known = max((y for y in TABLES if y <= year), default=min(TABLES))
    return TABLES[known], False
