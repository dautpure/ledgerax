"""App config for multi-tenancy."""

from django.apps import AppConfig


class TenancyConfig(AppConfig):
    """Accounts, companies, account users and per-company memberships."""

    name = "ledgerax.tenancy"
    label = "tenancy"

    def ready(self) -> None:
        """Connect the write guard for read-only "log in as" sessions."""
        from ledgerax.tenancy import impersonation

        impersonation.connect_signals()
