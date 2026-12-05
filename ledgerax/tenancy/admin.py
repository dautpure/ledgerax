"""Platform screens for customer accounts, companies, users' access and roles.

The platform area runs with the RLS bypass for staff users (see
:mod:`ledgerax.tenancy.middleware`), so the platform admin sees every account.
Adding an account also creates its ``admin@<name>.com`` customer admin.
"""

from typing import Any

from django.contrib import admin, messages
from django.http import HttpRequest

from ledgerax.tenancy.admins import ensure_customer_admin
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership


class CompanyInline(admin.TabularInline):
    """Companies inside an account."""

    model = Company
    fk_name = "account"
    extra = 0
    fields = ("name", "legal_form", "kvk_number", "vat_number", "parent")
    show_change_link = True


class AccountUserInline(admin.TabularInline):
    """Users with access to an account."""

    model = AccountUser
    extra = 0
    fields = ("user", "is_admin", "joined_at")
    readonly_fields = ("joined_at",)
    autocomplete_fields = ("user",)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    """Manage customer accounts, their plan, companies and users."""

    list_display = ("name", "slug", "plan", "is_demo", "company_count", "created_at")
    list_filter = ("is_demo", "plan")
    search_fields = ("name", "slug")
    readonly_fields = ("created_at",)
    inlines = (CompanyInline, AccountUserInline)

    def save_model(self, request: HttpRequest, obj: Account, form: Any, change: bool) -> None:
        """Save the account; for a new one, create its customer admin login.

        Args:
            request: The current request.
            obj: The account.
            form: The submitted form.
            change: False when the account is new.
        """
        super().save_model(request, obj, form, change)
        if not change:
            user = ensure_customer_admin(obj)
            messages.info(
                request,
                f"Customer admin {user.email} created. Set a password for it under Users.",
            )

    @admin.display(description="Companies")
    def company_count(self, obj: Account) -> int:
        """Number of companies in the account.

        Args:
            obj: The account row.

        Returns:
            Company count.
        """
        return Company.objects.filter(account=obj).count()


class MembershipInline(admin.TabularInline):
    """Roles that users have in a company."""

    model = Membership
    extra = 0
    fields = ("user", "role")
    autocomplete_fields = ("user",)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    """Manage companies and who has which role in them."""

    list_display = ("name", "account", "legal_form", "kvk_number", "vat_number")
    list_filter = ("legal_form", "account__is_demo")
    search_fields = ("name", "kvk_number", "vat_number", "account__name")
    list_select_related = ("account",)
    inlines = (MembershipInline,)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    """All company roles across accounts."""

    list_display = ("user", "company", "role", "account")
    list_filter = ("role",)
    search_fields = ("user__email", "company__name")
    list_select_related = ("user", "company", "account")
    autocomplete_fields = ("user",)
    exclude = ("account",)
