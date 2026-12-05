"""Platform admin views of sign-ups and join requests (read-only)."""

from __future__ import annotations

from django.contrib import admin
from django.http import HttpRequest

from ledgerax.signup.models import JoinRequest, Signup


class ReadOnlyAdmin(admin.ModelAdmin):
    """Show rows without letting the platform admin add or change them."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Never add rows here; people sign up themselves.

        Args:
            request: The current request.

        Returns:
            False.
        """
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        """Never change rows here; decisions belong to the customer admin.

        Args:
            request: The current request.
            obj: The row, if any.

        Returns:
            False.
        """
        return False


@admin.register(Signup)
class SignupAdmin(ReadOnlyAdmin):
    """Everyone who signed up themselves, and how far they got."""

    list_display = ("user", "kvk_number", "company_name", "status", "created_at", "confirmed_at")
    list_filter = ("status",)
    search_fields = ("user__email", "kvk_number", "company_name")


@admin.register(JoinRequest)
class JoinRequestAdmin(ReadOnlyAdmin):
    """Requests to join an existing customer, across all customers."""

    list_display = ("user", "company", "account", "status", "created_at", "decided_by")
    list_filter = ("status",)
    search_fields = ("user__email", "company__name", "company__kvk_number")
