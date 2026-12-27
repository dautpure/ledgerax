"""App configuration for the tax set-aside."""

from django.apps import AppConfig


class ReservesConfig(AppConfig):
    """Money put aside for VAT and income or corporate tax."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.reserves"
    verbose_name = "Tax set-aside"
