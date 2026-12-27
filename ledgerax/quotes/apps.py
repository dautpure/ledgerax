"""App configuration for quotes."""

from django.apps import AppConfig


class QuotesConfig(AppConfig):
    """Quotes that clients accept online."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.quotes"
