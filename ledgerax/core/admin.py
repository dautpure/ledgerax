"""Read-only audit log, server errors and request statistics in the admin console."""

from django.contrib import admin
from django.http import HttpRequest

from ledgerax.core.models import AuditEvent, ErrorEvent, RequestStat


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


class _ReadOnlyAdmin(admin.ModelAdmin):
    """Lists that only the app writes to."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Rows are written by the app only.

        Args:
            request: The current request.

        Returns:
            Always False.
        """
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Rows are measurements and cannot be edited.

        Args:
            request: The current request.
            obj: The row (unused).

        Returns:
            Always False.
        """
        return False


@admin.register(ErrorEvent)
class ErrorEventAdmin(_ReadOnlyAdmin):
    """Unhandled errors (HTTP 500), newest first; the traceback is in CloudWatch."""

    list_display = ("created_at", "exception", "path", "location", "user", "version")
    list_filter = ("exception", "version")
    search_fields = ("path", "exception", "message", "location")
    date_hierarchy = "created_at"


@admin.register(RequestStat)
class RequestStatAdmin(_ReadOnlyAdmin):
    """Requests, errors and response times per hour."""

    list_display = (
        "hour",
        "area",
        "requests",
        "average_ms",
        "max_ms",
        "slow",
        "client_errors",
        "server_errors",
    )
    list_filter = ("area",)
    date_hierarchy = "hour"

    @admin.display(description="Average ms")
    def average_ms(self, obj: RequestStat) -> int:
        """Show the average response time.

        Args:
            obj: The hour row.

        Returns:
            Milliseconds.
        """
        return obj.avg_ms
