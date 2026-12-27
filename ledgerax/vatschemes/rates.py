"""Pick the sales tax rate for a customer: KOR, ICP and OSS taken into account."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from ledgerax.books.models import TaxRate
from ledgerax.books.tax import default_tax_rate, ensure_tax_rates
from ledgerax.books.vat import EU_COUNTRIES, OSS_CODES, VatCode, default_sales_code
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.eu_rates import EU_RATES
from ledgerax.vatschemes.models import VatScheme
from ledgerax.vatschemes.status import VS, oss_active, scheme_of, status_from, status_on

SERVICE, PRODUCT, DIGITAL = Item.Kind.SERVICE, Item.Kind.PRODUCT, Item.Kind.DIGITAL


def sales_treatment(
    status: str, scheme: VatScheme | None, contact: Contact, day: dt.date, kind: str = SERVICE
) -> str:
    """The VAT treatment of a sale.

    Args:
        status: The company's VAT status on that date.
        scheme: Its scheme dates, if any.
        contact: The customer.
        day: The invoice date.
        kind: What is sold: a service, a product or a digital service.

    Returns:
        A :class:`~ledgerax.books.vat.VatCode` value.
    """
    country = (contact.country or "NL").upper()
    in_eu = country in EU_COUNTRIES
    business = bool(contact.vat_number)
    if in_eu and not business and kind != SERVICE and oss_active(scheme, day):
        # Taxed in the consumer's country, so the Dutch KOR doesn't cover it either.
        return (VatCode.SALES_OSS_GOODS if kind == PRODUCT else VatCode.SALES_OSS_SERVICE).value
    if status == VS.KOR:
        if kind != PRODUCT and in_eu and business:
            return VatCode.SALES_EU.value
        if kind != PRODUCT and country != "NL" and not in_eu:
            return VatCode.SALES_NON_EU_SERVICE.value
        return VatCode.SALES_KOR.value
    if kind == PRODUCT and in_eu and business:
        return VatCode.SALES_EU_GOODS.value
    return default_sales_code(country, business)


def oss_rate(company: Company, code: str, country: str, percent: Decimal | None = None) -> TaxRate:
    """The company's tax rate for another EU country, made on first use.

    Args:
        company: The company.
        code: ``SOS`` (digital services) or ``SOG`` (goods).
        country: The consumer's country.
        percent: One of the country's rates; the standard rate when left out.

    Returns:
        The rate.

    Raises:
        ValueError: If the country or percentage isn't in the EU table.
    """
    table = EU_RATES.get(country)
    if table is None or code not in OSS_CODES:
        raise ValueError(f"{country} has no one-stop-shop rate.")
    rate = table.standard if percent is None else percent
    if rate not in table.percentages:
        raise ValueError(f"{table.name} has no VAT rate of {rate}%.")
    found = TaxRate.objects.filter(
        company=company, treatment=code, country=country, rate=rate
    ).first()
    if found:
        return found
    what = "goods" if code == VatCode.SALES_OSS_GOODS.value else "digital services"
    with system_setup():
        made = TaxRate(
            company=company,
            name=f"{table.name} {rate.normalize():f}% {what} (OSS)",
            treatment=code,
            rate=rate,
            country=country,
        )
        made.save()
    return made


def _rate(company: Company, code: str, country: str) -> TaxRate:
    """The tax rate for a treatment, and for a country under the OSS.

    Args:
        company: The company.
        code: The treatment.
        country: The customer's country.

    Returns:
        The rate.
    """
    if code in OSS_CODES:
        return oss_rate(company, code, country)
    return default_tax_rate(company, code)


def sales_rate_for(
    company: Company, contact: Contact, day: dt.date, kind: str = SERVICE
) -> TaxRate:
    """The tax rate to start an invoice line with.

    Args:
        company: The seller.
        contact: The customer.
        day: The invoice date.
        kind: What is sold.

    Returns:
        The rate.
    """
    scheme = scheme_of(company)
    code = sales_treatment(status_from(company, scheme, day), scheme, contact, day, kind)
    return _rate(company, code, contact.country)


def standard_sales_rate(company: Company, day: dt.date | None = None) -> TaxRate:
    """The rate for an ordinary Dutch sale: 21%, or the exemption under the KOR.

    Args:
        company: The company.
        day: The date; today when left out.

    Returns:
        The rate.
    """
    kor = status_on(company, day) == VS.KOR
    return default_tax_rate(company, (VatCode.SALES_KOR if kor else VatCode.SALES_HIGH).value)


def sales_rate_map(company: Company, contacts: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """Default tax rates per customer, for prefilling invoice lines in the browser.

    Args:
        company: The company.
        contacts: The customers.

    Returns:
        ``{contact id: {"rate": id, "override": bool}}``, plus ``"goods"`` and
        ``"digital"`` rate ids where an item of that kind needs another rate.
        See :func:`ledgerax.books.tax.contact_rate_map`.
    """
    ensure_tax_rates(company)
    today = dt.date.today()
    scheme = scheme_of(company)
    status = status_from(company, scheme, today)
    cache: dict[tuple[str, str], int] = {}

    def rate_id(code: str, country: str) -> int:
        """Id of the rate for a treatment (cached)."""
        key = (code, country if code in OSS_CODES else "")
        if key not in cache:
            cache[key] = _rate(company, code, country).pk
        return cache[key]

    out: dict[str, dict[str, Any]] = {}
    for c in contacts:
        base = sales_treatment(status, scheme, c, today)
        row: dict[str, Any] = {
            "rate": rate_id(base, c.country),
            "override": base != VatCode.SALES_HIGH.value,
        }
        for name, kind in (("goods", PRODUCT), ("digital", DIGITAL)):
            code = sales_treatment(status, scheme, c, today, kind)
            if code != base:
                row[name] = rate_id(code, c.country)
        out[str(c.pk)] = row
    return out
