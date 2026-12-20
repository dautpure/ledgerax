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
        is_available: False for features that are planned but not built yet;
            they are listed on plans but marked "coming soon".
        sort_order: Position in feature lists, lowest first.
    """

    code = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=300, blank=True)
    is_available = models.BooleanField(
        "available now",
        default=True,
        db_default=True,
        help_text="Untick for features that are planned but not built yet.",
    )
    sort_order = models.PositiveSmallIntegerField(default=0, db_default=0)

    class Meta:
        ordering = ["sort_order", "name"]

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
        max_receipt_scans: Receipts the AI may read per account per month;
            empty for no limit.
        features: Features included in the plan.
        is_active: Inactive plans stay on existing accounts but are not offered.
        is_default: The plan every new self sign-up starts on; only one plan
            can be the default.
        sort_order: Position in plan lists, lowest first.
    """

    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=50, unique=True)
    monthly_price = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    max_companies = models.PositiveIntegerField(null=True, blank=True)
    max_users = models.PositiveIntegerField(null=True, blank=True)
    max_receipt_scans = models.PositiveIntegerField(
        "AI receipt scans per month",
        null=True,
        blank=True,
        help_text="Receipts read by AI per account per calendar month; empty for no limit. "
        "E-invoices don't count.",
    )
    features = models.ManyToManyField(Feature, blank=True, related_name="plans")
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(
        "default for new sign-ups",
        default=False,
        db_default=False,
        help_text="New customers who sign up themselves start on this plan.",
    )
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True),
                name="plans_one_default_plan",
            )
        ]

    def __str__(self) -> str:
        """Return the plan name."""
        return self.name


def default_plan() -> Plan | None:
    """Return the plan new self sign-ups start on.

    Returns:
        The active plan marked as default, else the cheapest active plan, else
        ``None`` when no plans exist.
    """
    plan = Plan.objects.filter(is_default=True, is_active=True).first()
    if plan is None:
        plan = Plan.objects.filter(is_active=True).order_by("sort_order", "monthly_price").first()
    return plan


def plan_has_feature(plan: Plan | None, code: str) -> bool:
    """Tell whether a plan includes a feature that is available now.

    Args:
        plan: The account's plan; ``None`` (no plan set) includes nothing.
        code: The feature code, e.g. ``vat_unity``.

    Returns:
        True when the plan lists the feature and the feature is built.
    """
    if plan is None:
        return False
    return plan.features.filter(code=code, is_available=True).exists()
