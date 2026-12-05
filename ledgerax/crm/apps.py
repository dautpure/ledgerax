"""App config for customers and suppliers."""

from django.apps import AppConfig


class CrmConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.crm"
    label = "crm"
    verbose_name = "Customers and suppliers"
