"""Pricing plans and features.

These are platform tables: they belong to Ledgerax itself, not to a customer,
so they have no ``account_id`` and no row-level security. Customers only see
the plan their own account is on. Billing (Mollie / Stripe) arrives in the
SaaS phase; for now the platform admin defines plans and assigns one to each
customer account.
"""

from __future__ import annotations

from django.db import models


class Feature(models.Model):
    """Something a plan can include, e.g. "Payroll" or "Multiple companies".

    Attributes:
        code: Stable identifier used in code checks, e.g. ``payroll``.
        name: Name shown to people.
        description: One sentence on what the feature gives.
    """

    code = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        """Return the feature name."""
        return self.name


class Plan(models.Model):
    """A pricing plan that customer accounts subscribe to.

    Attributes:
        name: Plan name shown to customers, e.g. "Starter".
        code: Stable identifier, e.g. ``starter``.
        monthly_price: Price per month excluding VAT, in euros.
        max_companies: Companies an account on this plan may have; empty for
            no limit.
        max_users: Users an account on this plan may have; empty for no limit.
        features: Features included in the plan.
        is_active: Inactive plans stay on existing accounts but are not offered.
        sort_order: Position in plan lists, lowest first.
    """

    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50, unique=True)
    monthly_price = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    max_companies = models.PositiveIntegerField(null=True, blank=True)
    max_users = models.PositiveIntegerField(null=True, blank=True)
    features = models.ManyToManyField(Feature, blank=True, related_name="plans")
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self) -> str:
        """Return the plan name."""
        return self.name
