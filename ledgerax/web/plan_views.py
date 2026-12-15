"""Plan screen: a customer admin sees the plans and moves their account up or down."""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect

from ledgerax.billing.models import SubscriptionInvoice
from ledgerax.plans.models import Feature, Plan
from ledgerax.plans.usage import check_plan_alert, usage
from ledgerax.web.access import can_write, shell
from ledgerax.web.team_views import customer_admin_view


@customer_admin_view
def plan(request: HttpRequest) -> HttpResponse:
    """Compare the plans, show usage, and switch plan on POST.

    Limits are not enforced yet: moving to a smaller plan is allowed with a
    warning. Ledgerax's monthly invoices to the account are listed below the
    plans (row-level security shows only this account's invoices).

    Args:
        request: GET for the page, POST with ``plan`` (a plan code) to switch.

    Returns:
        The plan page, or a redirect back to it.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    plans = list(Plan.objects.filter(is_active=True).prefetch_related("features"))
    if account.plan and account.plan not in plans:
        plans.append(account.plan)
    current = usage(account)
    if request.method == "POST":
        if not can_write(request):
            raise PermissionDenied("Read-only session.")
        chosen = get_object_or_404(Plan, code=request.POST.get("plan"), is_active=True)
        if chosen != account.plan:
            over = current.over(chosen)
            account.plan = chosen
            account.save(update_fields=["plan"])  # recorded by the audit signals
            text = f"Your account is now on the {chosen.name} plan."
            if over:
                text += (
                    " You are over its limits (" + "; ".join(over) + "); for now that is allowed."
                )
            messages.success(request, text)
            check_plan_alert(account)
        return redirect("web:plan")
    features = list(Feature.objects.filter(plans__in=plans).distinct())
    included = {p.pk: {f.pk for f in p.features.all()} for p in plans}
    rows = [(f, [f.pk in included[p.pk] for p in plans]) for f in features]
    context = {
        "plans": [(p, current.over(p)) for p in plans],
        "rows": rows,
        "usage": current,
        "invoices": list(SubscriptionInvoice.objects.filter(account=account)[:24]),
    }
    return shell(request, "web/plan.html", context, "plan")
