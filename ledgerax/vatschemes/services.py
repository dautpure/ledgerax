"""Save the KOR and one-stop-shop dates."""

from __future__ import annotations

import datetime as dt

from django.db import transaction

from ledgerax.books.models import VatPeriod
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.models import VatScheme
from ledgerax.vatschemes.periods import quarter_bounds, quarter_of
from ledgerax.vatschemes.status import VS, status_from


def save_kor_dates(company: Company, scheme: VatScheme, today: dt.date) -> list[str]:
    """Save the KOR dates and set the company's VAT switch to match today.

    Clearing the start date takes the company out of the KOR as if it never
    joined.

    Args:
        company: The company.
        scheme: The record with the new, validated dates.
        today: Reference date.

    Returns:
        Things the user should know about the dates; usually none.
    """
    with transaction.atomic():
        scheme.account_id = company.account_id
        scheme.save()
        # The switch only keeps "no VAT rights" apart; the dates do the rest.
        company.vat_status = VS.CHARGES
        company.vat_status = status_from(company, scheme, today)
        company.save(update_fields=["vat_status"])
    notes = []
    if scheme.kor_from and scheme.kor_from != quarter_bounds(*quarter_of(scheme.kor_from))[0]:
        notes.append(
            "The KOR normally starts on the first day of a VAT return period. "
            "Check the start date in the letter from the Belastingdienst."
        )
    if (
        scheme.kor_from
        and VatPeriod.objects.filter(company=company)
        .exclude(status=VatPeriod.Status.OPEN)
        .filter(year=scheme.kor_from.year, quarter=quarter_of(scheme.kor_from)[1])
        .exists()
    ):
        notes.append("The VAT return of the quarter in which the KOR starts is already final.")
    return notes
