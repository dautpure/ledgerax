"""What a person ticked off for a year, where Ledgerax can't see it by itself."""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models

from ledgerax.tenancy.models import Company, TenantModel


class ReadinessMark(TenantModel):
    """A year-end check that a person marked as done or not applicable.

    Attributes:
        company: The business.
        year: Start year of the financial year.
        item: Which check: private use, or the hours criterion.
        state: Not applicable, or proof kept.
        hours: For the hours criterion: total hours when it was marked. When
            the hours change afterwards, the mark no longer counts.
        marked_at: When.
        marked_by: Who.
    """

    class Item(models.TextChoices):
        """Checks that can be marked."""

        PRIVATE_USE = "private_use", "Private use"
        HOURS = "hours", "Hours criterion"

    class State(models.TextChoices):
        """What was marked."""

        NOT_APPLICABLE = "na", "Not applicable"
        PROOF_KEPT = "proof", "Checked, proof kept"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="readiness_marks")
    year = models.PositiveSmallIntegerField()
    item = models.CharField(max_length=12, choices=Item.choices)
    state = models.CharField(max_length=6, choices=State.choices)
    hours = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    marked_at = models.DateTimeField(auto_now=True)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year", "item"], name="readinessmark_unique")
        ]

    def __str__(self) -> str:
        """Return e.g. "Private use 2026: Not applicable"."""
        return f"{self.get_item_display()} {self.year}: {self.get_state_display()}"
