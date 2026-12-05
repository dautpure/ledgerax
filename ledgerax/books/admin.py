"""Admin console: read-only view of ledgers for platform support.

Postings are append-only, so the admin never adds, changes or deletes them.
"""

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from ledgerax.books.models import JournalEntry, JournalLine, LedgerAccount, TaxRate, VatPeriod


class ReadOnlyAdmin(admin.ModelAdmin):
    """Admin that only lists and shows rows."""

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Never add from the admin console."""
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Never change from the admin console."""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Never delete from the admin console."""
        return False


class JournalLineInline(admin.TabularInline):
    """Lines of an entry."""

    model = JournalLine
    extra = 0
    fields = ("ledger_account", "description", "debit", "credit", "vat_code", "contact")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """Never add lines from the admin console."""
        return False


@admin.register(JournalEntry)
class JournalEntryAdmin(ReadOnlyAdmin):
    """Journal entries of every company."""

    list_display = ("number", "company", "date", "description", "source", "vat_period")
    list_filter = ("source", "account__is_demo")
    search_fields = ("number", "description", "reference", "company__name")
    list_select_related = ("company", "vat_period")
    inlines = (JournalLineInline,)


@admin.register(LedgerAccount)
class LedgerAccountAdmin(ReadOnlyAdmin):
    """Charts of accounts of every company."""

    list_display = ("code", "name", "company", "type", "system_key", "is_active")
    list_filter = ("type", "is_active")
    search_fields = ("code", "name", "company__name")
    list_select_related = ("company",)


@admin.register(VatPeriod)
class VatPeriodAdmin(ReadOnlyAdmin):
    """VAT quarters of every company."""

    list_display = ("__str__", "company", "status")
    list_filter = ("status", "year", "quarter")
    list_select_related = ("company",)


@admin.register(TaxRate)
class TaxRateAdmin(ReadOnlyAdmin):
    """Tax rates of every company."""

    list_display = ("name", "company", "treatment", "rate", "is_system", "is_active")
    list_filter = ("treatment", "is_system", "is_active")
    search_fields = ("name", "company__name")
    list_select_related = ("company",)
