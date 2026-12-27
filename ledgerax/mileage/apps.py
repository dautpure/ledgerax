"""App configuration for the mileage log."""

from django.apps import AppConfig


class MileageConfig(AppConfig):
    """Vehicles, trips and the allowance per kilometre."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "ledgerax.mileage"
    verbose_name = "Mileage log"
