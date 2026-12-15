"""Make, pay and void Ledgerax's monthly invoices to its customers.

All functions run with the platform RLS bypass: billing is platform work.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.db import connection, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from ledgerax.billing.models import SubscriptionInvoice, month_start
from ledgerax.core import audit
from ledgerax.core.rls import bypass_rls
from ledgerax.tenancy.models import Account
from ledgerax.users.models import User

#: Dutch standard VAT rate on Ledgerax subscriptions.
VAT_RATE = Decimal("21.00")
#: Days a customer has to pay.
PAYMENT_DAYS = 14
_CENT = Decimal("0.01")
#: Postgres advisory lock that serialises invoice numbering.
_NUMBER_LOCK = 4_243_101


def vat_on(amount: Decimal, rate: Decimal = VAT_RATE) -> Decimal:
    """Calculate VAT on an amount, rounded half up to cents.

    Args:
        amount: Amount excluding VAT.
        rate: VAT percentage.

    Returns:
        The VAT amount.
    """
    return (amount * rate / 100).quantize(_CENT, rounding=ROUND_HALF_UP)


def _next_number(year: int, series: str = "LXB") -> str:
    """Return the next invoice number of a year; call inside the numbering lock.

    Args:
        year: The invoice year.
        series: ``LXB`` for real invoices, ``LXD`` for demo data, so demo
            invoices never use up real invoice numbers.

    Returns:
        E.g. ``LXB-2026-0007``.
    """
    prefix = f"{series}-{year}-"
    last = (
        SubscriptionInvoice.objects.filter(number__startswith=prefix)
        .order_by("-number")
        .values_list("number", flat=True)
        .first()
    )
    seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{seq:04d}"


def billable_accounts(period: dt.date, *, include_demo: bool = False) -> list[Account]:
    """List the accounts that still need an invoice for a month.

    An account is billed when its plan has a price above zero and it has no
    open or paid invoice for that month yet.

    Args:
        period: Any day in the month.
        include_demo: Also bill demo accounts (demo data only).

    Returns:
        The accounts, by name.
    """
    first = month_start(period)
    with bypass_rls():
        done = SubscriptionInvoice.objects.filter(period=first).exclude(
            status=SubscriptionInvoice.Status.VOID
        )
        qs = (
            Account.objects.filter(plan__monthly_price__gt=0)
            .exclude(pk__in=done.values("account_id"))
            .select_related("plan")
            .order_by("name")
        )
        if not include_demo:
            qs = qs.filter(is_demo=False)
        return list(qs)


def create_invoice(
    account: Account,
    period: dt.date,
    *,
    amount: Decimal | None = None,
    issued_on: dt.date | None = None,
    by: User | None = None,
) -> SubscriptionInvoice:
    """Make one month's invoice for an account.

    Args:
        account: The customer.
        period: Any day in the month billed.
        amount: Price excluding VAT; defaults to the plan's monthly price.
        issued_on: Invoice date; defaults to today.
        by: Platform admin who made it.

    Returns:
        The new open invoice.
    """
    issued = issued_on or timezone.localdate()
    price = account.plan.monthly_price if amount is None and account.plan else amount
    price = price or Decimal(0)
    vat = vat_on(price)
    with bypass_rls(), transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", [_NUMBER_LOCK])
        invoice = SubscriptionInvoice.objects.create(
            account=account,
            number=_next_number(issued.year, "LXD" if account.is_demo else "LXB"),
            period=month_start(period),
            plan=account.plan,
            plan_name=account.plan.name if account.plan else "",
            amount=price,
            vat_rate=VAT_RATE,
            vat_amount=vat,
            total=price + vat,
            issued_on=issued,
            due_on=issued + dt.timedelta(days=PAYMENT_DAYS),
            created_by=by,
        )
        audit.record(
            "billing.invoice",
            summary=f"Invoice {invoice.number} for {account.name}: {invoice.total} incl. VAT",
            account_id=account.pk,
        )
    return invoice


def invoice_month(
    period: dt.date, *, by: User | None = None, include_demo: bool = False
) -> list[SubscriptionInvoice]:
    """Make the month's invoices for every billable account.

    Running it twice for the same month makes nothing new.

    Args:
        period: Any day in the month billed.
        by: Platform admin who started it.
        include_demo: Also bill demo accounts.

    Returns:
        The invoices made.
    """
    return [
        create_invoice(account, period, by=by)
        for account in billable_accounts(period, include_demo=include_demo)
    ]


def mark_paid(
    invoice: SubscriptionInvoice, paid_on: dt.date | None = None, reference: str = ""
) -> bool:
    """Record that an open invoice was paid.

    Args:
        invoice: The invoice.
        paid_on: Payment date; defaults to today.
        reference: Bank reference, if any.

    Returns:
        True when it changed; False when it was not open.
    """
    if invoice.status != SubscriptionInvoice.Status.OPEN:
        return False
    with bypass_rls():
        invoice.status = SubscriptionInvoice.Status.PAID
        invoice.paid_on = paid_on or timezone.localdate()
        invoice.payment_reference = reference
        invoice.save(update_fields=["status", "paid_on", "payment_reference"])
        audit.record(
            "billing.paid",
            summary=f"Invoice {invoice.number} paid on {invoice.paid_on:%d-%m-%Y}",
            account_id=invoice.account_id,
        )
    return True


def void(invoice: SubscriptionInvoice) -> bool:
    """Cancel an open invoice; the month can then be invoiced again.

    Args:
        invoice: The invoice.

    Returns:
        True when it changed; False when it was not open.
    """
    if invoice.status != SubscriptionInvoice.Status.OPEN:
        return False
    with bypass_rls():
        invoice.status = SubscriptionInvoice.Status.VOID
        invoice.save(update_fields=["status"])
        audit.record(
            "billing.void",
            summary=f"Invoice {invoice.number} voided",
            account_id=invoice.account_id,
        )
    return True


@dataclass
class Receivables:
    """Money owed to and received by Ledgerax.

    Attributes:
        received_30d: Paid in the last 30 days, incl. VAT.
        received_count: Invoices paid in the last 30 days.
        due: Open and not yet late, incl. VAT.
        due_count: Open invoices not yet late.
        overdue: Open and past the due date, incl. VAT.
        overdue_count: Late invoices.
        invoiced_month: Invoiced for the current month (open or paid), incl. VAT.
    """

    received_30d: Decimal
    received_count: int
    due: Decimal
    due_count: int
    overdue: Decimal
    overdue_count: int
    invoiced_month: Decimal


def receivables(*, include_demo: bool = True) -> Receivables:
    """Sum payments received, due and overdue.

    Args:
        include_demo: Count invoices of demo accounts too (they are flagged
            on screen; production has none).

    Returns:
        The totals.
    """
    today = timezone.localdate()
    st = SubscriptionInvoice.Status
    with bypass_rls():
        qs = SubscriptionInvoice.objects.all()
        if not include_demo:
            qs = qs.filter(account__is_demo=False)
        r = qs.aggregate(
            rec=Sum("total", filter=Q(status=st.PAID, paid_on__gte=today - dt.timedelta(days=30))),
            rec_n=Count("pk", filter=Q(status=st.PAID, paid_on__gte=today - dt.timedelta(days=30))),
            due=Sum("total", filter=Q(status=st.OPEN, due_on__gte=today)),
            due_n=Count("pk", filter=Q(status=st.OPEN, due_on__gte=today)),
            late=Sum("total", filter=Q(status=st.OPEN, due_on__lt=today)),
            late_n=Count("pk", filter=Q(status=st.OPEN, due_on__lt=today)),
            month=Sum("total", filter=Q(period=month_start(today)) & ~Q(status=st.VOID)),
        )
    zero = Decimal("0.00")
    return Receivables(
        received_30d=r["rec"] or zero,
        received_count=r["rec_n"],
        due=r["due"] or zero,
        due_count=r["due_n"],
        overdue=r["late"] or zero,
        overdue_count=r["late_n"],
        invoiced_month=r["month"] or zero,
    )
