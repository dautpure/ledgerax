"""Admin console: customers and suppliers across accounts (platform support)."""

from django.contrib import admin

from ledgerax.crm.models import Contact, ContactPerson


class ContactPersonInline(admin.TabularInline):
    """People at a contact."""

    model = ContactPerson
    extra = 0
    exclude = ("account",)


@admin.register(Contact)
class ContactAdmin(admin.ModelAdmin):
    """Search contacts of every account."""

    list_display = ("name", "company", "is_customer", "is_supplier", "country", "vat_number")
    list_filter = ("is_customer", "is_supplier", "country", "account__is_demo")
    search_fields = ("name", "vat_number", "kvk_number", "company__name")
    list_select_related = ("company",)
    raw_id_fields = ("company",)
    exclude = ("account",)
    inlines = (ContactPersonInline,)
