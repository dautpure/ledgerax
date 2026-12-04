"""Read-only audit log in the admin console."""

from django.contrib import admin
from django.http import HttpRequest

from ledgerax.core.models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    """Browse audit events; they cannot be added, changed or deleted."""

    list_display = ("created_at", "action", "summary", "account", "actor", "ip_address")
    list_filter = ("action",)
    search_fields = ("summary", "object_type", "object_id")
    date_hierarchy = "created_at"

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Audit events are written by the app only.

        Args:
            request: The current request.

        Returns:
            Always False.
        """
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Audit events are immutable.

        Args:
            request: The current request.
            obj: The event (unused).

        Returns:
            Always False.
        """
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Audit events are never deleted from the console.

        Args:
            request: The current request.
            obj: The event (unused).

        Returns:
            Always False.
        """
        return False
