"""Where a company keeps its tax money, and every amount it put aside or took back."""

from __future__ import annotations

import datetime as dt
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.tenancy.models import Company, TenantModel


class ReserveSetting(TenantModel):
    """Where the tax money of a company is kept.

    Attributes:
        company: The company; each has one setting.
        kind: A savings account, or a virtual pot: the money stays in the
            normal bank account and Ledgerax only keeps count.
        iban: The savings account.
        holder: Name of the account holder, for the payment details.
        updated_at: When it was last changed.
    """

    class Kind(models.TextChoices):
        """Where the money is."""

        ACCOUNT = "account", "A savings account"
        POT = "pot", "A virtual pot (the money stays in my bank account)"

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="reserve")
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.ACCOUNT)
    iban = models.CharField("Savings account (IBAN)", max_length=34, blank=True)
    holder = models.CharField("Account holder", max_length=70, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        """Return the kind of reserve."""
        return f"Tax reserve: {self.get_kind_display()}"


class ReserveMove(TenantModel):
    """An amount a person put aside, or took back to pay the tax.

    Ledgerax doesn't make the transfer. The person does, and records it here.

    Attributes:
        company: The company.
        date: When it was marked.
        amount: Positive for money put aside, negative for money taken back.
        description: What it was for, e.g. "Reserve VAT Q4 2026 + IB 2026".
        created_at: When it was recorded.
        created_by: Who recorded it.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="reserve_moves")
    date = models.DateField(default=dt.date.today)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    description = models.CharField(max_length=140, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering: ClassVar = ["-date", "-id"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=~Q(amount=0), name="reservemove_not_zero")
        ]

    def __str__(self) -> str:
        """Return the date and amount."""
        return f"{self.date:%d-%m-%Y} {self.amount}"
