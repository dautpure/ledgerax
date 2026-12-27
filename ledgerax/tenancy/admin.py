"""Platform screens for customer accounts, companies, users' access and roles.

The platform area runs with the RLS bypass for staff users (see
:mod:`ledgerax.tenancy.middleware`), so the platform admin sees every account.
The customer admin is one of the account's users, ticked under *Users*
(``is_admin``) or chosen on the platform's "Log in as" account page.
"""

from typing import Any

from django.contrib import admin, messages
from django.db.models import Count, IntegerField, OuterRef, QuerySet, Subquery
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from ledgerax.tenancy.models import Account, AccountUser, Company, Membership


def _count(qs: QuerySet) -> Subquery:
    """Count the rows of a correlated queryset, for use in ``annotate``.

    Args:
        qs: A queryset filtered on ``OuterRef("pk")``.

    Returns:
        A subquery giving the count (empty when there are none).
    """
    counted = qs.order_by().values("account_id").annotate(n=Count("pk")).values("n")
    return Subquery(counted, output_field=IntegerField())


class CompanyInline(admin.TabularInline):
    """Companies inside an account."""

    model = Company
    fk_name = "account"
    extra = 0
    fields = ("name", "reference", "legal_form", "kvk_number", "vat_number", "parent")
    readonly_fields = ("reference",)
    show_change_link = True


class AccountUserInline(admin.TabularInline):
    """Users with access to an account."""

    model = AccountUser
    extra = 0
    fields = ("user", "is_admin", "joined_at")
    verbose_name = "user"
    verbose_name_plural = "users (tick one or more as customer admin)"
    readonly_fields = ("joined_at",)
    autocomplete_fields = ("user",)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    """Manage customer accounts, their plan, companies and users."""

    list_display = (
        "account_id",
        "name",
        "plan",
        "companies_and_users",
        "ai_reading",
        "status",
        "created_at",
        "open_link",
    )
    list_display_links = ("name",)
    list_filter = ("is_demo", "plan", "receipt_ai_model")
    search_fields = ("name", "slug")
    readonly_fields = ("created_at",)
    inlines = (CompanyInline, AccountUserInline)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Account]:
        """Count companies and users in the same query as the list.

        Args:
            request: The current request.

        Returns:
            Accounts with ``n_companies`` and ``n_users``.
        """
        return (
            super()
            .get_queryset(request)
            .select_related("plan")
            .annotate(
                n_companies=_count(Company.objects.filter(account=OuterRef("pk"))),
                n_users=_count(AccountUser.objects.filter(account=OuterRef("pk"))),
            )
        )

    @admin.display(description="Account ID", ordering="pk")
    def account_id(self, obj: Account) -> str:
        """Show the account number the way support quotes it.

        Args:
            obj: The account row.

        Returns:
            E.g. ``ACC-043``.
        """
        return format_html('<span class="lx-mono">ACC-{}</span>', f"{obj.pk:03d}")

    @admin.display(description="Companies / users", ordering="n_companies")
    def companies_and_users(self, obj: Account) -> str:
        """Show how many companies and users the account has.

        Args:
            obj: The account row (annotated by :meth:`get_queryset`).

        Returns:
            E.g. ``2 companies · 14 users``.
        """
        c = getattr(obj, "n_companies", 0) or 0
        u = getattr(obj, "n_users", 0) or 0
        return f"{c} compan{'y' if c == 1 else 'ies'} · {u} user{'' if u == 1 else 's'}"

    @admin.display(description="AI receipts", ordering="receipt_ai_model")
    def ai_reading(self, obj: Account) -> str:
        """Show which AI model reads the account's receipts.

        Args:
            obj: The account row.

        Returns:
            The model's name, or "Off".
        """
        from ledgerax.receipts.ai_models import BY_CODE

        model = BY_CODE.get(obj.receipt_ai_model)
        return model.name if model else "Off"

    def save_model(self, request: HttpRequest, obj: Account, form: Any, change: bool) -> None:
        """Answer the customer's open requests when AI receipt reading is switched on.

        Args:
            request: The current request.
            obj: The account.
            form: The admin form.
            change: True when editing.
        """
        from ledgerax.receipts.ai_access import answer_requests

        super().save_model(request, obj, form, change)
        if change and obj.receipt_ai_model and "receipt_ai_model" in form.changed_data:
            done = answer_requests(obj, request.user)  # type: ignore[arg-type]
            if done:
                messages.success(request, f"Answered {done} open request(s) for AI reading.")

    @admin.display(description="Status", ordering="is_demo")
    def status(self, obj: Account) -> str:
        """Show a status badge: demo, near a plan limit, or active.

        Args:
            obj: The account row.

        Returns:
            Badge markup.
        """
        if obj.is_demo:
            return mark_safe('<span class="lx-badge lx-badge-info">Demo</span>')
        if obj.plan_alert:
            return mark_safe('<span class="lx-badge lx-badge-warn">Near plan limit</span>')
        return mark_safe('<span class="lx-badge lx-badge-good">Active</span>')

    @admin.display(description="")
    def open_link(self, obj: Account) -> str:
        """Link to the support page with the account's companies and roles.

        Args:
            obj: The account row.

        Returns:
            An "Open" link.
        """
        return format_html(
            '<a href="{}" title="Companies, users and roles">Open →</a>',
            reverse("platform_account", args=[obj.pk]),
        )


class MembershipInline(admin.TabularInline):
    """Roles that users have in a company."""

    model = Membership
    extra = 0
    fields = ("user", "role")
    autocomplete_fields = ("user",)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    """Manage companies and who has which role in them."""

    list_display = ("name", "reference", "account", "legal_form", "kvk_number", "vat_number")
    list_filter = ("legal_form", "account__is_demo")
    search_fields = ("name", "reference", "kvk_number", "vat_number", "account__name")
    list_select_related = ("account",)
    readonly_fields = ("reference",)
    inlines = (MembershipInline,)

    def get_inlines(self, request: object, obj: Company | None) -> list[type]:
        """Show granted modules next to the roles.

        Args:
            request: The current request.
            obj: The company, or None when adding.

        Returns:
            The inline classes.
        """
        from ledgerax.modules.admin import ModuleGrantInline

        return [MembershipInline, ModuleGrantInline]


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    """All company roles across accounts."""

    list_display = ("user", "company", "role", "account")
    list_filter = ("role",)
    search_fields = ("user__email", "company__name")
    list_select_related = ("user", "company", "account")
    autocomplete_fields = ("user",)
    exclude = ("account",)
