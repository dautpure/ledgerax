"""App configuration for recurring invoices."""

from django.apps import AppConfig


class RecurringConfig(AppConfig):
    """Invoices that are made on a schedule."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.recurring"
