"""Admin console: read-only quotes for platform support."""

from django.contrib import admin

from ledgerax.books.admin import ReadOnlyAdmin
from ledgerax.quotes.models import Quote


@admin.register(Quote)
class QuoteAdmin(ReadOnlyAdmin):
    """Quotes of every company. The secret of the client's link is never shown."""

    list_display = ("__str__", "company", "contact", "issue_date", "status", "total")
    list_filter = ("status", "account__is_demo")
    search_fields = ("number", "title", "contact__name", "company__name")
    list_select_related = ("company", "contact")
    exclude = ("token",)
