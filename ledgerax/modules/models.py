"""Module grants and service requests.

Both are tenant rows: they carry ``account_id`` and row-level security keeps
accounts apart. Customers create service requests for their own companies;
only the platform admin (who works with the RLS bypass under ``/platform/``)
creates or revokes grants.
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.tenancy.models import Company, TenantModel


def module_choices() -> list[tuple[str, str]]:
    """Choices for a module field, from :data:`ledgerax.modules.rules.MODULES`.

    Returns:
        ``(code, label)`` pairs.
    """
    from ledgerax.modules.rules import MODULES

    return [(m.code, m.label) for m in MODULES]


class ServiceRequest(TenantModel):
    """A customer's request to Ledgerax support, e.g. to switch on a module.

    Attributes:
        company: The company it is about; its public ID tells support which one.
        module: The module asked for; empty for any other question.
        topic: Something other than a module that support can switch on from the
            request; empty for a module or a free question.
        subject: Short summary.
        message: What the customer needs, in their words.
        status: Open, done or declined.
        requested_by: Who filed it.
        created_at: When it was filed.
        answered_by: The platform admin who handled it.
        answered_at: When it was handled.
        answer: Note to the customer, shown with the request.
    """

    class Status(models.TextChoices):
        """Where the request stands."""

        OPEN = "open", "Open"
        DONE = "done", "Done"
        DECLINED = "declined", "Declined"

    class Topic(models.TextChoices):
        """Things for the whole account that support can switch on."""

        RECEIPT_AI = "receipt_ai", "AI reading of receipts"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="service_requests")
    module = models.CharField(max_length=30, blank=True, choices=module_choices)
    topic = models.CharField(
        max_length=30, blank=True, default="", db_default="", choices=Topic.choices
    )
    subject = models.CharField(max_length=150)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    answered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    answered_at = models.DateTimeField(null=True, blank=True)
    answer = models.TextField("Note to the customer", blank=True)

    class Meta:
        ordering: ClassVar = ["-created_at"]

    def __str__(self) -> str:
        """Return "SR-12: subject"."""
        return f"{self.number}: {self.subject}"

    @property
    def number(self) -> str:
        """Request number shown to the customer, e.g. ``SR-12``."""
        return f"SR-{self.pk}"


class ModuleGrant(TenantModel):
    """A module the platform admin switched on for one company.

    A grant adds to what the rules give; it never hides anything. Revoking
    sets ``revoked_at`` and keeps the row as history.

    Attributes:
        company: The company that gets the module.
        module: Module code, see :data:`ledgerax.modules.rules.MODULES`.
        request: The service request that asked for it, if any.
        note: Why it was granted.
        granted_by: The platform admin.
        granted_at: When.
        revoked_at: When it was taken away again; empty while active.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="module_grants")
    module = models.CharField(max_length=30, choices=module_choices)
    request = models.ForeignKey(
        ServiceRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name="grants"
    )
    note = models.CharField(max_length=200, blank=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    granted_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering: ClassVar = ["company", "module"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "module"],
                condition=Q(revoked_at__isnull=True),
                name="modulegrant_one_active_per_module",
            )
        ]

    def __str__(self) -> str:
        """Return "module for company"."""
        return f"{self.get_module_display()} for {self.company}"
