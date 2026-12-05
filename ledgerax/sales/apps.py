"""App config for sales invoicing."""

from django.apps import AppConfig


class SalesConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.sales"
    label = "sales"
    verbose_name = "Invoices and credit notes"
