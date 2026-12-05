"""Admin console: read-only bills and expenses for platform support."""

from django.contrib import admin

from ledgerax.books.admin import ReadOnlyAdmin
from ledgerax.purchases.models import Bill, Expense


@admin.register(Bill)
class BillAdmin(ReadOnlyAdmin):
    """Supplier bills of every company."""

    list_display = ("__str__", "company", "bill_date", "status", "total")
    list_filter = ("status", "account__is_demo")
    search_fields = ("supplier_reference", "contact__name", "company__name")
    list_select_related = ("company", "contact")


@admin.register(Expense)
class ExpenseAdmin(ReadOnlyAdmin):
    """Expenses of every company."""

    list_display = ("__str__", "company", "date", "gross_amount", "paid_from")
    list_filter = ("paid_from", "account__is_demo")
    search_fields = ("merchant", "description", "company__name")
    list_select_related = ("company",)
