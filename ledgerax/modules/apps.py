"""App config for modules."""

from django.apps import AppConfig


class ModulesConfig(AppConfig):
    """See the package docstring."""

    name = "ledgerax.modules"
    label = "modules"
    verbose_name = "Modules and service requests"

    def ready(self) -> None:
        """Connect the signal that switches a module on when its first row is added."""
        from ledgerax.modules import signals  # noqa: F401
