"""App config for pricing plans and features."""

from django.apps import AppConfig


class PlansConfig(AppConfig):
    """Pricing plans and features, managed by the platform admin."""

    name = "ledgerax.plans"
    verbose_name = "Pricing plans"
