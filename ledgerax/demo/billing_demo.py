"""Demo customer invoices from Ledgerax: paid, open and overdue months."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from django.utils import timezone

from ledgerax.billing import services
from ledgerax.billing.models import month_start
from ledgerax.tenancy.models import Account

#: Prices used for demo invoices while the real plan prices are still zero.
DEMO_PRICES = {
    "core": Decimal("19.00"),
    "advanced": Decimal("49.00"),
    "enterprise": Decimal("129.00"),
}


def seed_account_billing(account: Account) -> int:
    """Invoice a demo account for the last four months.

    The two oldest months are paid a week after the invoice date. Every third
    demo account has not paid last month (overdue); the others paid it a few
    days late. The current month is open.

    Args:
        account: A demo account.

    Returns:
        Number of invoices made.
    """
    plan = account.plan
    price = plan.monthly_price if plan and plan.monthly_price else None
    if price is None:
        price = DEMO_PRICES.get(plan.code if plan else "", Decimal("19.00"))
    today = timezone.localdate()
    current = month_start(today)
    months: list[dt.date] = []
    first = current
    for _ in range(4):
        months.insert(0, first)
        first = month_start(first - dt.timedelta(days=1))
    late_payer = account.pk % 3 == 0
    for i, period in enumerate(months):
        issued = period if period < current else min(period, today)
        invoice = services.create_invoice(account, period, amount=price, issued_on=issued)
        last_month = i == len(months) - 2
        if i < len(months) - 2 or (last_month and not late_payer):
            services.mark_paid(
                invoice, issued + dt.timedelta(days=7), reference=f"NL-{invoice.number}"
            )
    return len(months)
