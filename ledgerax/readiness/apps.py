"""App configuration for the year-end readiness score."""

from django.apps import AppConfig


class ReadinessConfig(AppConfig):
    """Checks that a year is complete before it is closed or moved to a BV."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.readiness"
    verbose_name = "Year-end readiness"
