"""Admin console: read-only time entries for platform support."""

from django.contrib import admin

from ledgerax.books.admin import ReadOnlyAdmin
from ledgerax.timesheets.models import TimeEntry


@admin.register(TimeEntry)
class TimeEntryAdmin(ReadOnlyAdmin):
    """Time entries of every company."""

    list_display = ("date", "company", "contact", "user", "hours", "billable")
    list_filter = ("billable", "account__is_demo")
    search_fields = ("description", "contact__name", "company__name")
    list_select_related = ("company", "contact", "user")
