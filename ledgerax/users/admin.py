"""Admin console screens for users."""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from ledgerax.users.models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """Manage sign-in identities; account and company access is managed elsewhere."""

    ordering = ("email",)
    list_display = (
        "email",
        "first_name",
        "last_name",
        "is_staff",
        "is_active",
        "is_demo",
        "last_login",
    )
    list_filter = ("is_staff", "is_active", "is_demo")
    search_fields = ("email", "first_name", "last_name")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name")}),
        ("Sign-in", {"fields": ("cognito_sub", "last_login", "date_joined")}),
        ("Platform permissions", {"fields": ("is_active", "is_staff", "is_superuser", "is_demo")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("email", "password1", "password2")}),)
    readonly_fields = ("last_login", "date_joined", "cognito_sub")
