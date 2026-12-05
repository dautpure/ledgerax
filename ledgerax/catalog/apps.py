"""App config for products and services."""

from django.apps import AppConfig


class CatalogConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.catalog"
    label = "catalog"
    verbose_name = "Products and services"
