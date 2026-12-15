"""App config for owner."""

from django.apps import AppConfig


class OwnerConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.owner"
    label = "owner"
    verbose_name = "Owner: income tax, hours, private account"
