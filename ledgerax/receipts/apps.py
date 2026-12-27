"""App config for receipts."""

from django.apps import AppConfig


class ReceiptsConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.receipts"
    label = "receipts"
    verbose_name = "Receipt inbox"
