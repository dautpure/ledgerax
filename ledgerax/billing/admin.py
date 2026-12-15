"""Customer invoices in the platform console: list, mark paid, void."""

from __future__ import annotations

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.html import format_html

from ledgerax.billing import services
from ledgerax.billing.models import SubscriptionInvoice
from ledgerax.web.templatetags.ui import eur

_BADGES = {
    "open": ("lx-badge-info", "Open"),
    "overdue": ("lx-badge-bad", "Overdue"),
    "paid": ("lx-badge-good", "Paid"),
    "void": ("lx-badge-neutral", "Void"),
}


@admin.register(SubscriptionInvoice)
class SubscriptionInvoiceAdmin(admin.ModelAdmin):
    """Ledgerax's monthly plan invoices to its customers."""

    list_display = (
        "number",
        "account",
        "period_month",
        "plan_name",
        "total_eur",
        "due_on",
        "state_badge",
        "paid_on",
    )
    list_filter = ("status", "period", "account__is_demo")
    search_fields = ("number", "account__name", "payment_reference")
    list_select_related = ("account",)
    date_hierarchy = "period"
    actions = ("mark_paid_today", "void_invoices")
    readonly_fields = (
        "account",
        "number",
        "period",
        "plan",
        "plan_name",
        "amount",
        "vat_rate",
        "vat_amount",
        "total",
        "issued_on",
        "due_on",
        "status",
        "created_by",
    )
    fields = (*readonly_fields, "paid_on", "payment_reference")

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Invoices are made with *Create monthly invoices*, not one by one.

        Args:
            request: The current request.

        Returns:
            Always False.
        """
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Invoices are never deleted; void them instead.

        Args:
            request: The current request.
            obj: The invoice (unused).

        Returns:
            Always False.
        """
        return False

    @admin.display(description="Month", ordering="period")
    def period_month(self, obj: SubscriptionInvoice) -> str:
        """Show the month billed.

        Args:
            obj: The invoice.

        Returns:
            E.g. ``Dec 2026``.
        """
        return f"{obj.period:%b %Y}"

    @admin.display(description="Total incl. VAT", ordering="total")
    def total_eur(self, obj: SubscriptionInvoice) -> str:
        """Show the total, right-aligned, the Dutch way.

        Args:
            obj: The invoice.

        Returns:
            E.g. ``€ 59,29``.
        """
        return format_html('<span class="lx-money">{}</span>', eur(obj.total))

    @admin.display(description="Status", ordering="status")
    def state_badge(self, obj: SubscriptionInvoice) -> str:
        """Show open, overdue (with days late), paid or void.

        Args:
            obj: The invoice.

        Returns:
            Badge markup.
        """
        css, label = _BADGES[obj.state]
        if obj.is_overdue:
            label = f"Overdue {obj.days_late} d"
        return format_html('<span class="lx-badge {}">{}</span>', css, label)

    @admin.action(description="Mark as paid today")
    def mark_paid_today(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Record payment of the ticked open invoices.

        Args:
            request: The current request.
            queryset: The ticked invoices.
        """
        n = sum(services.mark_paid(inv) for inv in queryset)
        messages.success(request, f"{n} invoice{'s' if n != 1 else ''} marked as paid.")

    @admin.action(description="Void (cancel) open invoices")
    def void_invoices(self, request: HttpRequest, queryset: QuerySet) -> None:
        """Cancel the ticked open invoices.

        Args:
            request: The current request.
            queryset: The ticked invoices.
        """
        n = sum(services.void(inv) for inv in queryset)
        messages.success(request, f"{n} invoice{'s' if n != 1 else ''} voided.")
