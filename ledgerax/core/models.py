"""Audit log model.

Every change to tenancy data, and every sign-in, writes an
:class:`AuditEvent`. Rows are append-only from the app's point of view and are
protected by row-level security like every other tenant table.
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models


class AuditEvent(models.Model):
    """One recorded action.

    Attributes:
        account: Tenant the event belongs to; empty for platform events such
            as a failed sign-in.
        actor: User who did it; empty for system actions.
        action: Machine-readable verb, e.g. ``create``, ``update``,
            ``delete``, ``login``, ``demo.seed``.
        object_type: ``app_label.model`` of the changed object, if any.
        object_id: Primary key of the changed object, as text.
        summary: Human-readable one-line description.
        changes: Field values after the change (or before, for deletes).
        ip_address: Client IP when the event came from a web request.
        created_at: When it happened.
    """

    account = models.ForeignKey(
        "tenancy.Account",
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        related_name="+",
        db_constraint=False,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        related_name="+",
        db_constraint=False,
    )
    action = models.CharField(max_length=40, db_index=True)
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=300, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes: ClassVar = [models.Index(fields=["account", "-created_at"])]

    def __str__(self) -> str:
        """Return a short description with the time."""
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.summary}"


class RequestStat(models.Model):
    """Request counts and timings per hour, for the platform overview.

    Written by :class:`ledgerax.core.monitoring.RequestMonitorMiddleware` in
    small batches (one upsert per process every half minute), so measuring
    costs no database write per request. A platform table: no tenant data,
    no row-level security.

    Attributes:
        hour: Start of the hour (UTC).
        area: ``app`` for customer screens, ``platform`` for ``/platform/``.
        requests: Requests answered in that hour.
        server_errors: Responses with status 500 or higher.
        client_errors: Responses with status 400-499.
        slow: Requests that took longer than the slow threshold.
        total_ms: Sum of response times, for the average.
        max_ms: Slowest response.
    """

    hour = models.DateTimeField()
    area = models.CharField(max_length=10)
    requests = models.PositiveIntegerField(default=0)
    server_errors = models.PositiveIntegerField(default=0)
    client_errors = models.PositiveIntegerField(default=0)
    slow = models.PositiveIntegerField(default=0)
    total_ms = models.BigIntegerField(default=0)
    max_ms = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-hour", "area"]
        verbose_name = "request statistic"
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["hour", "area"], name="requeststat_hour_area")
        ]

    def __str__(self) -> str:
        """Return the hour, area and request count."""
        return f"{self.hour:%Y-%m-%d %H:00} {self.area}: {self.requests} requests"

    @property
    def avg_ms(self) -> int:
        """Return the average response time in milliseconds.

        Returns:
            0 when there were no requests.
        """
        return round(self.total_ms / self.requests) if self.requests else 0


class ErrorEvent(models.Model):
    """An unhandled error (HTTP 500) in a web request.

    Recorded by :func:`ledgerax.core.monitoring.record_error`. Keeps what the
    platform admin needs to recognise the problem; the full traceback stays in
    the application log (CloudWatch). A platform table: no row-level security.

    Attributes:
        created_at: When it happened.
        method: HTTP method.
        path: The URL path (no query string, which can hold personal data).
        exception: Exception class, e.g. ``ValueError``.
        message: First 500 characters of the error message.
        location: Innermost Ledgerax frame, ``file:line in function``.
        user: Signed-in user, if any.
        version: Release that raised it.
    """

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=300)
    exception = models.CharField(max_length=200)
    message = models.CharField(max_length=500, blank=True)
    location = models.CharField(max_length=300, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        related_name="+",
        db_constraint=False,
    )
    version = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "server error"

    def __str__(self) -> str:
        """Return the time, exception and path."""
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.exception} at {self.path}"
