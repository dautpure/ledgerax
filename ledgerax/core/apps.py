"""App config for cross-cutting building blocks."""

from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Row-level security helpers, audit log, health check and base models."""

    name = "ledgerax.core"
    label = "core"

    def ready(self) -> None:
        """Connect the audit-log and error-monitoring signal handlers."""
        from ledgerax.core import audit

        audit.connect_signals()
        from ledgerax.core import monitoring

        monitoring.connect_signals()
        from ledgerax.core import admin_site  # noqa: F401 - applies admin branding
