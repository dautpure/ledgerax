"""Platform admin screens for pricing plans and features."""

from django.contrib import admin

from ledgerax.plans.models import Feature, Plan
from ledgerax.tenancy.models import Account


@admin.register(Feature)
class FeatureAdmin(admin.ModelAdmin):
    """Define the features plans can include."""

    list_display = ("name", "code", "is_available", "sort_order", "description")
    list_editable = ("is_available", "sort_order")
    list_filter = ("is_available",)
    search_fields = ("name", "code")
    prepopulated_fields = {"code": ("name",)}


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    """Define pricing plans and which features they include."""

    list_display = (
        "name",
        "code",
        "monthly_price",
        "max_companies",
        "max_users",
        "max_receipt_scans",
        "is_active",
        "is_default",
        "customer_count",
    )
    list_filter = ("is_active", "is_default")
    search_fields = ("name", "code")
    filter_horizontal = ("features",)
    prepopulated_fields = {"code": ("name",)}

    @admin.display(description="Customers")
    def customer_count(self, obj: Plan) -> int:
        """Number of customer accounts on the plan.

        Args:
            obj: The plan row.

        Returns:
            Account count.
        """
        return Account.objects.filter(plan=obj).count()
