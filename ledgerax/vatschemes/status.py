"""Which VAT scheme applies to a company on a date.

The company's ``vat_status`` switch says how it handles VAT in general. Once
the KOR dates are known they decide per date, so an invoice from before the
start still charges VAT and one from after the end does so again.
"""

from __future__ import annotations

import datetime as dt

from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.models import VatScheme

VS = Company.VatStatus


def scheme_of(company: Company) -> VatScheme | None:
    """The company's scheme dates, if it ever joined one.

    Args:
        company: The company.

    Returns:
        The dates, or None.
    """
    return VatScheme.objects.filter(company=company).first()


def scheme_or_new(company: Company) -> VatScheme:
    """The company's scheme dates, or an unsaved empty record.

    Args:
        company: The company.

    Returns:
        The record.
    """
    return scheme_of(company) or VatScheme(account_id=company.account_id, company=company)


def status_from(company: Company, scheme: VatScheme | None, day: dt.date) -> str:
    """The VAT status on a date, given the scheme dates.

    Args:
        company: The company.
        scheme: Its scheme dates, if any.
        day: The date.

    Returns:
        A ``Company.VatStatus`` value.
    """
    if company.vat_status == VS.NONE or scheme is None or scheme.kor_from is None:
        return company.vat_status
    inside = scheme.kor_from <= day and (scheme.kor_until is None or day <= scheme.kor_until)
    return VS.KOR if inside else VS.CHARGES


def status_on(company: Company, day: dt.date | None = None) -> str:
    """The VAT status of a company on a date.

    Args:
        company: The company.
        day: The date; today when left out.

    Returns:
        A ``Company.VatStatus`` value.
    """
    if company.vat_status == VS.NONE:
        return company.vat_status
    return status_from(company, scheme_of(company), day or dt.date.today())


def knows_kor(company: Company) -> bool:
    """Whether the company uses, used or is about to use the KOR.

    Args:
        company: The company.

    Returns:
        True when the KOR rate should be offered on invoices.
    """
    if company.vat_status == VS.KOR:
        return True
    scheme = scheme_of(company)
    return bool(scheme and scheme.kor_from)


def can_deduct_vat(company: Company, day: dt.date) -> bool:
    """Whether input VAT on a purchase of that date may be deducted.

    Under the KOR, and without VAT rights, the VAT on a purchase is part of
    the cost.

    Args:
        company: The company.
        day: Date of the bill or expense.

    Returns:
        True when the company charges VAT on that date.
    """
    return status_on(company, day) == VS.CHARGES


def oss_active(scheme: VatScheme | None, start: dt.date, end: dt.date | None = None) -> bool:
    """Whether the one-stop shop applies on a date or in some part of a period.

    Args:
        scheme: The company's scheme dates, if any.
        start: The date, or the first day of the period.
        end: Last day of the period.

    Returns:
        True when the company is in the OSS then.
    """
    if scheme is None or scheme.oss_from is None:
        return False
    last = end or start
    return scheme.oss_from <= last and (scheme.oss_until is None or scheme.oss_until >= start)
