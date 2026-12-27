"""When a company uses the KOR and the one-stop shop, and what it filed."""

from __future__ import annotations

import datetime as dt
from typing import ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from ledgerax.tenancy.models import Company, TenantModel


class VatScheme(TenantModel):
    """The dates on which a company joined and left the KOR and the OSS.

    Attributes:
        company: The company.
        kor_from: First day under the small business scheme (KOR), as in the
            letter from the Belastingdienst.
        kor_until: Last day under the KOR; empty while it applies.
        oss_from: First day the company charges the VAT of the consumer's
            country and reports it in the one-stop shop (Unieregeling).
        oss_until: Last day in the one-stop shop; empty while it applies.
    """

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="vat_scheme")
    kor_from = models.DateField("KOR starts on", null=True, blank=True)
    kor_until = models.DateField("Last day under the KOR", null=True, blank=True)
    oss_from = models.DateField("OSS starts on", null=True, blank=True)
    oss_until = models.DateField("Last day in the OSS", null=True, blank=True)

    class Meta:
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(kor_until__isnull=True) | Q(kor_until__gte=F("kor_from")),
                name="vatscheme_kor_dates",
            ),
            models.CheckConstraint(
                condition=Q(oss_until__isnull=True) | Q(oss_until__gte=F("oss_from")),
                name="vatscheme_oss_dates",
            ),
        ]

    def __str__(self) -> str:
        """Return "VAT schemes of company"."""
        return f"VAT schemes of {self.company}"

    def clean(self) -> None:
        """Check that each scheme ends after it starts.

        Raises:
            ValidationError: If an end date is before its start date.
        """
        for start, end in (("kor_from", "kor_until"), ("oss_from", "oss_until")):
            first, last = getattr(self, start), getattr(self, end)
            if last and (not first or last < first):
                raise ValidationError({end: "The last day can't be before the first."})


class Filing(TenantModel):
    """A listing or return the user copied into Mijn Belastingdienst Zakelijk.

    The figures are kept as filed, so a later change to that period shows up
    as a correction in the next listing or return.

    Attributes:
        start: First day of the period.
        end: Last day of the period.
        figures: What was filed (see the services for the layout).
        filed_at: When it was marked filed.
        filed_by: Who marked it.
        reference: Reference from the receipt.
    """

    start = models.DateField()
    end = models.DateField()
    figures = models.JSONField(default=dict)
    filed_at = models.DateTimeField(auto_now_add=True)
    filed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reference = models.CharField(max_length=60, blank=True)

    class Meta:
        abstract = True

    @property
    def label(self) -> str:
        """The period in words, e.g. "Q1 2027" or "Jan 2027"."""
        return period_label(self.start, self.end)


class IcpFiling(Filing):
    """A filed ICP listing of one company (a month, two months or a quarter).

    Attributes:
        company: The company.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="icp_filings")

    class Meta:
        ordering = ["-start"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "start"], name="icpfiling_unique_start"),
        ]

    def __str__(self) -> str:
        """Return e.g. "ICP listing Q1 2027"."""
        return f"ICP listing {self.label}"


class OssFiling(Filing):
    """A filed one-stop-shop return of one company (always a quarter).

    Attributes:
        company: The company.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="oss_filings")

    class Meta:
        ordering = ["-start"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "start"], name="ossfiling_unique_start"),
        ]

    def __str__(self) -> str:
        """Return e.g. "OSS return Q1 2027"."""
        return f"OSS return {self.label}"


def period_label(start: dt.date, end: dt.date) -> str:
    """Name a filing period.

    Args:
        start: First day.
        end: Last day.

    Returns:
        "Q1 2027" for a quarter, "Jan 2027" for a month, "Jan-Feb 2027" for two.
    """
    if end.month - start.month == 2:
        return f"Q{(start.month + 2) // 3} {start.year}"
    if start.month == end.month:
        return f"{start:%b %Y}"
    return f"{start:%b}-{end:%b %Y}"
