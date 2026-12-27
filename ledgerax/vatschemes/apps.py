"""App configuration for the VAT schemes."""

from django.apps import AppConfig


class VatSchemesConfig(AppConfig):
    """Registers the VAT schemes app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.vatschemes"
    verbose_name = "VAT schemes (KOR, ICP, OSS)"
