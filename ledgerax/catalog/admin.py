"""Admin console: products and services across accounts (platform support)."""

from django.contrib import admin

from ledgerax.catalog.models import Item


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    """Search items of every account."""

    list_display = ("name", "company", "kind", "is_sold", "is_purchased", "is_active")
    list_filter = ("kind", "is_sold", "is_purchased", "account__is_demo")
    search_fields = ("name", "company__name")
    list_select_related = ("company",)
    raw_id_fields = ("company",)
    exclude = ("account",)
