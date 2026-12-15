"""The invoice Ledgerax sends a customer account for its plan, once a month.

These are Ledgerax's own sales to its customers (not the customers' invoices
to their clients, which live in :mod:`ledgerax.sales`). One invoice per
account per month, for the plan's monthly price plus 21% VAT, due in 14 days.
The platform admin marks it paid by hand until payment links (Mollie/Stripe)
are added. The table is a tenant table: a customer sees only its own invoices.
"""

from __future__ import annotations

import datetime as dt
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils import timezone

from ledgerax.tenancy.models import TenantModel


class SubscriptionInvoice(TenantModel):
    """Ledgerax's invoice to a customer account for one month of its plan.

    Attributes:
        account: The customer billed (from :class:`TenantModel`).
        number: Invoice number, ``LXB-<year>-<0001>``, sequential per year.
        period: First day of the month billed.
        plan: The plan billed; ``plan_name`` keeps its name as invoiced.
        plan_name: Plan name when the invoice was made.
        amount: Price excluding VAT.
        vat_rate: VAT percentage, copied when the invoice is made.
        vat_amount: VAT, rounded half up to cents.
        total: Amount including VAT.
        issued_on: Invoice date.
        due_on: Payment due date.
        status: Open, paid or void.
        paid_on: When the payment arrived.
        payment_reference: Bank reference of the payment, if noted.
        created_by: Platform admin who made the invoices, if any.
    """

    class Status(models.TextChoices):
        """Where an invoice stands; "overdue" is an open invoice past its due date."""

        OPEN = "open", "Open"
        PAID = "paid", "Paid"
        VOID = "void", "Void"

    number = models.CharField(max_length=20, unique=True)
    period = models.DateField()
    plan = models.ForeignKey(
        "plans.Plan", null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    plan_name = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2)
    vat_amount = models.DecimalField(max_digits=18, decimal_places=2)
    total = models.DecimalField(max_digits=18, decimal_places=2)
    issued_on = models.DateField()
    due_on = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    paid_on = models.DateField(null=True, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering: ClassVar = ["-period", "number"]
        verbose_name = "customer invoice"
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["account", "period"],
                condition=~models.Q(status="void"),
                name="subscriptioninvoice_one_per_month",
            ),
            models.CheckConstraint(
                condition=models.Q(total=models.F("amount") + models.F("vat_amount")),
                name="subscriptioninvoice_total_adds_up",
            ),
        ]

    def __str__(self) -> str:
        """Return the number and the month billed."""
        return f"{self.number} ({self.period:%B %Y})"

    @property
    def is_overdue(self) -> bool:
        """Tell whether the invoice is open past its due date.

        Returns:
            True when unpaid and late.
        """
        return self.status == self.Status.OPEN and self.due_on < timezone.localdate()

    @property
    def state(self) -> str:
        """Return the status as shown: open, overdue, paid or void.

        Returns:
            The display state key.
        """
        return "overdue" if self.is_overdue else self.status

    @property
    def days_late(self) -> int:
        """Count the days past the due date.

        Returns:
            0 unless overdue.
        """
        if not self.is_overdue:
            return 0
        return (timezone.localdate() - self.due_on).days


def month_start(day: dt.date) -> dt.date:
    """Return the first day of the month of ``day``.

    Args:
        day: Any date.

    Returns:
        The first of that month.
    """
    return day.replace(day=1)
