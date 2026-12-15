"""Platform screen: make this month's customer invoices."""

from __future__ import annotations

import datetime as dt

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from ledgerax.billing import services
from ledgerax.billing.models import month_start


def _period(value: str | None) -> dt.date:
    """Read a ``YYYY-MM`` month, defaulting to the current month.

    Args:
        value: The month as typed.

    Returns:
        The first day of that month.
    """
    try:
        return dt.date.fromisoformat(f"{value}-01")
    except (TypeError, ValueError):
        return month_start(timezone.localdate())


@staff_member_required
def run(request: HttpRequest) -> HttpResponse:
    """Preview and make one month's invoices for every paying customer.

    Args:
        request: GET with optional ``month`` (``YYYY-MM``) to preview; POST to make them.

    Returns:
        The preview page, or a redirect to the invoice list after making them.
    """
    period = _period(request.POST.get("month") or request.GET.get("month"))
    if request.method == "POST":
        made = services.invoice_month(period, by=request.user)  # type: ignore[arg-type]
        messages.success(
            request,
            f"{len(made)} invoice{'s' if len(made) != 1 else ''} made for {period:%B %Y}.",
        )
        return redirect("admin:billing_subscriptioninvoice_changelist")
    accounts = services.billable_accounts(period)
    rows = [
        (a, a.plan.monthly_price, services.vat_on(a.plan.monthly_price))
        for a in accounts
        if a.plan is not None
    ]
    context = {
        **admin.site.each_context(request),
        "title": "Create monthly invoices",
        "period": period,
        "rows": [(a, price, vat, price + vat) for a, price, vat in rows],
        "total": sum((price + vat for _, price, vat in rows), start=services.Decimal(0)),
        "vat_rate": services.VAT_RATE,
        "payment_days": services.PAYMENT_DAYS,
    }
    return render(request, "billing/run.html", context)
