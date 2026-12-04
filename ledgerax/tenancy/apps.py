"""App config for multi-tenancy."""

from django.apps import AppConfig


class TenancyConfig(AppConfig):
    """Accounts, companies, account users and per-company memberships."""

    name = "ledgerax.tenancy"
    label = "tenancy"
