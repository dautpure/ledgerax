"""Admin console: read-only bank data for platform support."""

from django.contrib import admin

from ledgerax.bank.models import BankAccount, BankImport, BankTransaction
from ledgerax.books.admin import ReadOnlyAdmin


@admin.register(BankAccount)
class BankAccountAdmin(ReadOnlyAdmin):
    """Bank accounts of every company."""

    list_display = ("__str__", "company", "iban", "ledger_account", "is_active")
    list_filter = ("account__is_demo",)
    search_fields = ("name", "iban", "company__name")
    list_select_related = ("company", "ledger_account")


@admin.register(BankImport)
class BankImportAdmin(ReadOnlyAdmin):
    """Statement uploads of every company."""

    list_display = (
        "file_name",
        "company",
        "bank_account",
        "rows_new",
        "rows_duplicate",
        "created_at",
    )
    list_filter = ("account__is_demo",)
    search_fields = ("file_name", "company__name")
    list_select_related = ("company", "bank_account")


@admin.register(BankTransaction)
class BankTransactionAdmin(ReadOnlyAdmin):
    """Bank lines of every company."""

    list_display = ("date", "company", "amount", "counterparty_name", "status")
    list_filter = ("status", "account__is_demo")
    search_fields = ("counterparty_name", "description", "company__name")
    list_select_related = ("company",)
