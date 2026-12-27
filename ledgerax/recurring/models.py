"""Recurring invoices: a schedule with lines, and the invoices it made.

A :class:`RecurringInvoice` is a template, not a document: it has no number
and posts nothing. On each due date the daily job (or the *Create due
invoices* button) makes an ordinary invoice from it, as a draft to check or
finalised straight away. :class:`RecurringRun` links each invoice to the date
it was scheduled for; the database allows one run per date, so an invoice is
never made twice.
"""

from __future__ import annotations

import calendar
import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.db import models
from django.db.models import Q
from django.utils import timezone

from ledgerax.core.money import ZERO
from ledgerax.crm.models import Contact
from ledgerax.sales.lines import SalesLine
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company, TenantModel

#: Text in a line description that is replaced by the period billed.
PERIOD_MARK = "{period}"


def add_months(date: dt.date, months: int, day: int | None = None) -> dt.date:
    """Move a date by whole months, staying inside the month.

    Args:
        date: The date.
        months: Months to add; may be negative.
        day: Preferred day of the month (defaults to the date's own), so a
            schedule on the 31st returns to the 31st after February.

    Returns:
        The new date, on the last day of the month when it is too short.
    """
    index = date.year * 12 + date.month - 1 + months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return dt.date(year, month + 1, min(day or date.day, last))


class RecurringInvoice(TenantModel):
    """A schedule that makes invoices for one customer.

    Attributes:
        company: The seller.
        contact: The customer.
        name: Name in the list, e.g. "Monthly retainer".
        status: Active, paused (makes nothing) or ended.
        every_months: Months between invoices.
        next_date: Date of the next invoice.
        day_of_month: Day the schedule aims for, kept when a short month
            moves an invoice to its last day.
        end_date: No invoices after this date.
        billed_period: Whether an invoice bills the period it falls in or the
            one before.
        on_due: What to do on the due date: leave a draft or finalise it.
        reference: Customer's reference, copied to each invoice.
        notes: Text printed under the lines of each invoice.
        problem: Why the last run needs attention; empty when all is well.
        created_at: When the schedule was made.
    """

    class Status(models.TextChoices):
        """Whether the schedule runs."""

        ACTIVE = "active", "Active"
        PAUSED = "paused", "Paused"
        ENDED = "ended", "Ended"

    class Every(models.IntegerChoices):
        """How often."""

        MONTH = 1, "Every month"
        QUARTER = 3, "Every quarter"
        HALF_YEAR = 6, "Every half year"
        YEAR = 12, "Every year"

    class BilledPeriod(models.TextChoices):
        """Which period an invoice is for."""

        CURRENT = "current", "The period that starts in the invoice month (in advance)"
        PREVIOUS = "previous", "The period before the invoice month (afterwards)"

    class OnDue(models.TextChoices):
        """What happens on the due date."""

        DRAFT = "draft", "Make a draft that I check and finalise"
        FINALISE = "finalise", "Finalise it: number it and post it to the books"

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="recurring_invoices"
    )
    contact = models.ForeignKey(
        Contact, on_delete=models.RESTRICT, related_name="recurring_invoices"
    )
    name = models.CharField(max_length=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PAUSED)
    every_months = models.PositiveSmallIntegerField(
        "How often", choices=Every.choices, default=Every.MONTH
    )
    next_date = models.DateField("Next invoice date", default=timezone.localdate)
    day_of_month = models.PositiveSmallIntegerField(editable=False)
    end_date = models.DateField("Last day", null=True, blank=True)
    billed_period = models.CharField(
        "Period billed", max_length=10, choices=BilledPeriod.choices, default=BilledPeriod.CURRENT
    )
    on_due = models.CharField(
        "On the invoice date", max_length=10, choices=OnDue.choices, default=OnDue.DRAFT
    )
    reference = models.CharField("Customer's reference", max_length=100, blank=True)
    notes = models.TextField(blank=True)
    problem = models.CharField(max_length=300, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["next_date", "id"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(every_months__in=[1, 3, 6, 12]), name="recurring_every_months_valid"
            ),
            models.CheckConstraint(
                condition=Q(day_of_month__gte=1, day_of_month__lte=31), name="recurring_day_valid"
            ),
        ]

    def __str__(self) -> str:
        """Return the name."""
        return self.name

    def save(self, *args: object, **kwargs: object) -> None:
        """Take the day of the month from the first date when it isn't set yet.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if self.day_of_month is None:
            self.day_of_month = self.next_date.day
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def is_active(self) -> bool:
        """True while the schedule makes invoices."""
        return self.status == self.Status.ACTIVE

    @property
    def subtotal(self) -> Decimal:
        """Amount of one invoice excluding VAT."""
        return sum((line.net_amount for line in self.lines.all()), ZERO)

    def date_after(self, date: dt.date) -> dt.date:
        """The invoice date that follows a given one.

        Args:
            date: An invoice date of this schedule.

        Returns:
            The next date.
        """
        return add_months(date, self.every_months, self.day_of_month)

    def upcoming(self, count: int = 4) -> list[dt.date]:
        """The coming invoice dates.

        Args:
            count: How many at most.

        Returns:
            Dates up to the end date; empty when ended.
        """
        if self.status == self.Status.ENDED:
            return []
        dates: list[dt.date] = []
        date = self.next_date
        while len(dates) < count and (self.end_date is None or date <= self.end_date):
            dates.append(date)
            date = self.date_after(date)
        return dates

    def period_label(self, date: dt.date) -> str:
        """The calendar months an invoice bills, in words.

        Args:
            date: The scheduled invoice date.

        Returns:
            E.g. "January 2027", "January to March 2027" or "2027".
        """
        first = date.replace(day=1)
        if self.billed_period == self.BilledPeriod.PREVIOUS:
            first = add_months(first, -self.every_months)
        last = add_months(first, self.every_months - 1)
        if self.every_months == 1:
            return f"{first:%B %Y}"
        if first.year != last.year:
            return f"{first:%B %Y} to {last:%B %Y}"
        if self.every_months == 12:
            return str(first.year)
        return f"{first:%B} to {last:%B %Y}"


class RecurringLine(SalesLine):
    """One line of a recurring invoice.

    Attributes:
        recurring: The schedule.
    """

    parent_field = "recurring"

    recurring = models.ForeignKey(RecurringInvoice, on_delete=models.CASCADE, related_name="lines")


class RecurringRun(TenantModel):
    """One invoice made by a schedule.

    Attributes:
        recurring: The schedule.
        scheduled_for: The due date it was made for.
        invoice: The invoice; empty when its draft was deleted.
        created_at: When it was made.
    """

    recurring = models.ForeignKey(RecurringInvoice, on_delete=models.CASCADE, related_name="runs")
    scheduled_for = models.DateField()
    invoice = models.OneToOneField(
        Invoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="recurring_run"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-scheduled_for"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["recurring", "scheduled_for"], name="recurring_one_run_per_date"
            )
        ]

    def __str__(self) -> str:
        """Return the schedule and the date."""
        return f"{self.recurring} {self.scheduled_for:%d-%m-%Y}"
