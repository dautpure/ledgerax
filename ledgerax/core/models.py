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
