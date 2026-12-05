"""Time entries: who worked how long for which customer, and where it was billed.

The chain *time entry → invoice line → invoice → VAT period* is kept in the
database, so for any hour worked you can see which invoice billed it and in
which VAT return the turnover was declared.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.core.money import money
from ledgerax.crm.models import Contact
from ledgerax.sales.models import InvoiceLine
from ledgerax.tenancy.models import Company, TenantModel


class TimeEntry(TenantModel):
    """Hours worked on one day for one customer.

    Attributes:
        company: Company the work is billed from.
        user: Who did the work.
        contact: Customer the work was for.
        date: Day worked.
        hours: Hours, in decimals (1.5 = 1 h 30 min).
        description: What was done; becomes the invoice line text.
        hourly_rate: Rate excluding VAT.
        billable: Non-billable time is recorded but never invoiced.
        invoice_line: The invoice line that billed this entry, if any.
        created_at: When it was recorded.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="time_entries")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="time_entries")
    date = models.DateField(default=dt.date.today, db_index=True)
    hours = models.DecimalField(max_digits=5, decimal_places=2)
    description = models.CharField(max_length=300)
    hourly_rate = models.DecimalField(max_digits=18, decimal_places=2)
    billable = models.BooleanField(default=True)
    invoice_line = models.ForeignKey(
        InvoiceLine,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="time_entries",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name_plural = "time entries"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(hours__gt=0, hours__lte=24), name="timeentry_hours_0_24"
            ),
            models.CheckConstraint(condition=Q(hourly_rate__gte=0), name="timeentry_rate_positive"),
        ]

    def __str__(self) -> str:
        """Return "date contact hours"."""
        return f"{self.date:%d-%m-%Y} {self.contact} {self.hours} h"

    @property
    def amount(self) -> Decimal:
        """Hours times rate, rounded to cents."""
        return money(self.hours * self.hourly_rate)

    @property
    def is_billed(self) -> bool:
        """True once the entry is on an invoice (draft or final)."""
        return self.invoice_line_id is not None

    @property
    def is_locked(self) -> bool:
        """True once the invoice that billed it is final; it can't change then."""
        line = self.invoice_line
        return bool(line is not None and not line.invoice.is_draft)
