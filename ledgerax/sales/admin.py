"""Admin console: read-only invoices for platform support."""

from django.contrib import admin

from ledgerax.books.admin import ReadOnlyAdmin
from ledgerax.sales.models import Invoice


@admin.register(Invoice)
class InvoiceAdmin(ReadOnlyAdmin):
    """Invoices and credit notes of every company."""

    list_display = ("__str__", "company", "contact", "issue_date", "status", "total")
    list_filter = ("kind", "status", "account__is_demo")
    search_fields = ("number", "contact__name", "company__name")
    list_select_related = ("company", "contact")
