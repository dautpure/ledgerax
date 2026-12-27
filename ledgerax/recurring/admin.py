"""Admin console: read-only recurring invoices for platform support."""

from django.contrib import admin

from ledgerax.books.admin import ReadOnlyAdmin
from ledgerax.recurring.models import RecurringInvoice


@admin.register(RecurringInvoice)
class RecurringInvoiceAdmin(ReadOnlyAdmin):
    """Recurring invoices of every company."""

    list_display = ("name", "company", "contact", "status", "every_months", "next_date", "on_due")
    list_filter = ("status", "every_months", "on_due", "account__is_demo")
    search_fields = ("name", "contact__name", "company__name")
    list_select_related = ("company", "contact")
