"""App config for the general ledger."""

from django.apps import AppConfig


class BooksConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.books"
    label = "books"
    verbose_name = "General ledger"
