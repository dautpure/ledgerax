"""Platform screens: service requests and per-company module grants.

The platform admin finds a company by the ID the customer quotes
(``LX-…``), grants the module the request asks for with one action, or adds
a grant by hand. Grants and requests are audited.
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils import timezone

from ledgerax.modules.models import ModuleGrant, ServiceRequest
from ledgerax.modules.services import grant_module, revoke_grant


@admin.register(ServiceRequest)
class ServiceRequestAdmin(admin.ModelAdmin):
    """Customers' service requests; grant the requested module in one click."""

    list_display = (
        "number",
        "subject",
        "company",
        "company_reference",
        "module",
        "status",
        "created_at",
    )
    list_filter = ("status", "module", "topic")
    search_fields = ("company__reference", "company__name", "subject", "requested_by__email")
    list_select_related = ("company", "requested_by")
    readonly_fields = (
        "account",
        "company",
        "module",
        "topic",
        "subject",
        "message",
        "requested_by",
        "created_at",
        "answered_by",
        "answered_at",
    )
    fields = (
        "company",
        "module",
        "topic",
        "subject",
        "message",
        "requested_by",
        "created_at",
        "status",
        "answer",
        "answered_by",
        "answered_at",
    )
    actions = ("grant_requested_module", "switch_on_receipt_ai", "decline")

    @admin.display(description="Company ID", ordering="company__reference")
    def company_reference(self, obj: ServiceRequest) -> str:
        """The company ID the customer quoted.

        Args:
            obj: The request.

        Returns:
            The ID.
        """
        return obj.company.reference or ""

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Requests come from customers, not from the platform.

        Args:
            request: The current request.

        Returns:
            False.
        """
        return False

    def save_model(
        self, request: HttpRequest, obj: ServiceRequest, form: Any, change: bool
    ) -> None:
        """Stamp who answered when the status changes.

        Args:
            request: The current request.
            obj: The request.
            form: The admin form.
            change: True when editing.
        """
        if "status" in form.changed_data and obj.status != ServiceRequest.Status.OPEN:
            obj.answered_by = request.user  # type: ignore[assignment]
            obj.answered_at = timezone.now()
        super().save_model(request, obj, form, change)

    @admin.action(description="Grant the requested module to that company")
    def grant_requested_module(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Switch on each request's module for its company and mark it done.

        Args:
            request: The current request.
            queryset: Selected requests.
        """
        done = 0
        for req in queryset.select_related("company"):
            if not req.module:
                messages.warning(request, f"{req.number} names no module; answer it by hand.")
                continue
            grant_module(
                req.company,
                req.module,
                request.user,  # type: ignore[arg-type]
                request=req,
                note=f"Service request {req.number}",
            )
            done += 1
        if done:
            messages.success(request, f"Granted {done} module(s).")

    @admin.action(description="Switch on AI receipt reading for that account")
    def switch_on_receipt_ai(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Switch AI reading on for the accounts that asked, and answer them.

        Args:
            request: The current request.
            queryset: Selected requests.
        """
        from ledgerax.receipts.ai_access import switch_on

        for req in queryset.select_related("account"):
            if (
                req.topic != ServiceRequest.Topic.RECEIPT_AI
                or req.status != ServiceRequest.Status.OPEN
            ):
                messages.warning(
                    request, f"{req.number} is not an open request for AI receipt reading."
                )
                continue
            switch_on(req.account, request.user)  # type: ignore[arg-type]
            messages.success(request, f"AI receipt reading is on for {req.account}.")

    @admin.action(description="Decline")
    def decline(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Mark open requests declined.

        Args:
            request: The current request.
            queryset: Selected requests.
        """
        for req in queryset.filter(status=ServiceRequest.Status.OPEN):
            req.status = ServiceRequest.Status.DECLINED
            req.answered_by = request.user  # type: ignore[assignment]
            req.answered_at = timezone.now()
            req.save()


@admin.register(ModuleGrant)
class ModuleGrantAdmin(admin.ModelAdmin):
    """Modules switched on for one company on top of what its legal form gives."""

    list_display = (
        "company",
        "company_reference",
        "module",
        "granted_by",
        "granted_at",
        "revoked_at",
    )
    list_filter = ("module", ("revoked_at", admin.EmptyFieldListFilter))
    search_fields = ("company__reference", "company__name")
    list_select_related = ("company", "granted_by")
    autocomplete_fields = ("company",)
    fields = ("company", "module", "note", "request", "granted_by", "granted_at", "revoked_at")
    readonly_fields = ("request", "granted_by", "granted_at", "revoked_at")
    actions = ("revoke",)

    @admin.display(description="Company ID", ordering="company__reference")
    def company_reference(self, obj: ModuleGrant) -> str:
        """The company's public ID.

        Args:
            obj: The grant.

        Returns:
            The ID.
        """
        return obj.company.reference or ""

    def get_readonly_fields(self, request: HttpRequest, obj: ModuleGrant | None = None) -> Any:
        """Company and module can't change after granting; revoke and grant again instead.

        Args:
            request: The current request.
            obj: The grant, or None when adding.

        Returns:
            The read-only fields.
        """
        if obj is not None:
            return (*self.readonly_fields, "company", "module")
        return self.readonly_fields

    def save_model(self, request: HttpRequest, obj: ModuleGrant, form: Any, change: bool) -> None:
        """Fill in the account and who granted it.

        Args:
            request: The current request.
            obj: The grant.
            form: The admin form.
            change: True when editing.
        """
        if not change:
            obj.account_id = obj.company.account_id
            obj.granted_by = request.user  # type: ignore[assignment]
        super().save_model(request, obj, form, change)

    @admin.action(description="Revoke (keep as history)")
    def revoke(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Take the selected modules away again.

        Args:
            request: The current request.
            queryset: Selected grants.
        """
        for grant in queryset:
            revoke_grant(grant)


class ModuleGrantInline(admin.TabularInline):
    """Granted modules on the company's platform page."""

    model = ModuleGrant
    extra = 0
    fields = ("module", "note", "granted_by", "granted_at", "revoked_at")
    readonly_fields = ("granted_by", "granted_at", "revoked_at")
    verbose_name_plural = "modules granted on top of the legal form"

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Grants are added or revoked, not edited, from here.

        Args:
            request: The current request.
            obj: The company.

        Returns:
            False.
        """
        return False
