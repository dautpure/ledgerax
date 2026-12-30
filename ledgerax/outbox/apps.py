"""App config for customer e-mail."""

from django.apps import AppConfig


class OutboxConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.outbox"
    label = "outbox"
    verbose_name = "E-mail to customers"
