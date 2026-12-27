"""Standard and reduced VAT rates of the other EU countries.

Used to prefill one-stop-shop rates. Which goods or services get a reduced
rate differs per country, so the user picks a reduced rate deliberately.
Compared on :data:`CHECKED_ON` in two published overviews; the authority is
the European Commission's database (:data:`TEDB_URL`). When a country changes
a rate, change it here: Ledgerax then makes a new tax rate for new invoices
and leaves the old one on old invoices.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

CHECKED_ON = dt.date(2026, 12, 26)
TEDB_URL = "https://ec.europa.eu/taxation_customs/tedb/"


@dataclass(frozen=True)
class EuRate:
    """VAT rates of one country.

    Attributes:
        country: ISO code.
        name: Country name.
        standard: Standard rate in percent.
        reduced: Reduced rates in percent.
    """

    country: str
    name: str
    standard: Decimal
    reduced: tuple[Decimal, ...]

    @property
    def percentages(self) -> tuple[Decimal, ...]:
        """Every rate, standard first."""
        return (self.standard, *self.reduced)

    @property
    def flag_code(self) -> str:
        """Country code as VAT numbers and EU forms write it (EL for Greece)."""
        return vat_prefix(self.country)


def _r(country: str, name: str, standard: str, *reduced: str) -> EuRate:
    """Shorthand for one row of the table.

    Args:
        country: ISO code.
        name: Country name.
        standard: Standard rate.
        *reduced: Reduced rates.

    Returns:
        The row.
    """
    return EuRate(country, name, Decimal(standard), tuple(Decimal(r) for r in reduced))


EU_RATES: dict[str, EuRate] = {
    r.country: r
    for r in (
        _r("AT", "Austria", "20", "13", "10", "4.9"),
        _r("BE", "Belgium", "21", "12", "6"),
        _r("BG", "Bulgaria", "20", "9"),
        _r("HR", "Croatia", "25", "13", "5"),
        _r("CY", "Cyprus", "19", "9", "5", "3"),
        _r("CZ", "Czechia", "21", "12"),
        _r("DK", "Denmark", "25"),
        _r("EE", "Estonia", "24", "13", "9"),
        _r("FI", "Finland", "25.5", "13.5", "10"),
        _r("FR", "France", "20", "10", "5.5", "2.1"),
        _r("DE", "Germany", "19", "7"),
        _r("GR", "Greece", "24", "13", "6", "4"),
        _r("HU", "Hungary", "27", "18", "5"),
        _r("IE", "Ireland", "23", "13.5", "9", "4.8"),
        _r("IT", "Italy", "22", "10", "5", "4"),
        _r("LV", "Latvia", "21", "12", "5"),
        _r("LT", "Lithuania", "21", "12", "5"),
        _r("LU", "Luxembourg", "17", "14", "8", "3"),
        _r("MT", "Malta", "18", "12", "7", "5"),
        _r("PL", "Poland", "23", "8", "5"),
        _r("PT", "Portugal", "23", "13", "6"),
        _r("RO", "Romania", "21", "11"),
        _r("SK", "Slovakia", "23", "19", "5"),
        _r("SI", "Slovenia", "22", "9.5", "5"),
        _r("ES", "Spain", "21", "10", "4"),
        _r("SE", "Sweden", "25", "12", "6"),
    )
}


def vat_prefix(country: str) -> str:
    """The prefix of a country's VAT numbers.

    Args:
        country: ISO country code.

    Returns:
        The same code, except ``EL`` for Greece.
    """
    return "EL" if country == "GR" else country


def country_name(country: str) -> str:
    """English name of an EU country.

    Args:
        country: ISO code.

    Returns:
        The name, or the code if it isn't in the table.
    """
    found = EU_RATES.get(country)
    return found.name if found else country


def rate_type(country: str, rate: Decimal) -> str:
    """Tell whether a percentage is the country's standard or a reduced rate.

    Args:
        country: ISO code.
        rate: The percentage.

    Returns:
        ``"Standard"`` or ``"Reduced"``, as the OSS return asks. A percentage
        above every reduced rate counts as standard, so an old standard rate
        stays right after the country changed it.
    """
    found = EU_RATES.get(country)
    if found is None or not found.reduced:
        return "Standard"
    return "Standard" if rate > max(found.reduced) else "Reduced"
