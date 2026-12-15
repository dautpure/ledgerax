"""Figures for the platform overview at ``/platform/``.

The left tree already lists every section, so the overview shows how the
platform is doing: customers, sign-ins, errors, traffic and response times,
service requests and plan revenue. Everything is read with the platform RLS
bypass that the platform area runs under.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import connection
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from ledgerax.core.models import AuditEvent, ErrorEvent, RequestStat


@dataclass
class HourBar:
    """One hour in the traffic chart.

    Attributes:
        hour: Start of the hour, in local time.
        requests: Requests answered.
        avg_ms: Average response time.
        errors: Server errors.
        height: Bar height as a percentage of the busiest hour.
    """

    hour: dt.datetime
    requests: int
    avg_ms: int
    errors: int
    height: int


@dataclass
class Health:
    """Live checks taken when the overview is opened.

    Attributes:
        db_ms: Round trip of ``SELECT 1``, in milliseconds.
        db_size: Database size, human readable.
        connections: Open database connections.
        version: Running release.
        env: Environment name.
    """

    db_ms: float
    db_size: str
    connections: int
    version: str
    env: str


@dataclass
class Overview:
    """Everything the platform overview shows.

    Attributes:
        new_customers: Accounts created in the last 30 days (real ones).
        new_customers_demo: Demo accounts created in the same period.
        customers: All real accounts.
        sign_ins: Successful sign-ins in the last 24 hours.
        failed_sign_ins: Failed sign-ins in the last 24 hours.
        errors_24h: Server errors in the last 24 hours.
        errors_7d: Server errors in the last 7 days.
        requests_24h: Requests in the last 24 hours.
        avg_ms_24h: Average response time over those requests.
        slow_24h: Requests slower than a second.
        open_requests: Open service requests.
        pending_joins: Join requests waiting for a decision.
        plan_revenue: Monthly plan prices of real accounts summed.
        paying: Real accounts on a paid plan.
        money: Payments received, due and overdue
            (:class:`ledgerax.billing.services.Receivables`).
        overdue_invoices: The longest-overdue customer invoices.
        traffic: Last 24 hours, oldest first.
        health: Live checks.
        latest_errors: The newest server errors.
        recent_sign_ins: The newest sign-ins and failed attempts.
        newest_customers: The newest accounts, with user counts.
        service_requests: The oldest open service requests.
    """

    new_customers: int
    new_customers_demo: int
    customers: int
    sign_ins: int
    failed_sign_ins: int
    errors_24h: int
    errors_7d: int
    requests_24h: int
    avg_ms_24h: int
    slow_24h: int
    open_requests: int
    pending_joins: int
    plan_revenue: Decimal
    paying: int
    money: Any = None
    overdue_invoices: list = field(default_factory=list)
    traffic: list[HourBar] = field(default_factory=list)
    health: Health | None = None
    latest_errors: list[ErrorEvent] = field(default_factory=list)
    recent_sign_ins: list[AuditEvent] = field(default_factory=list)
    newest_customers: list = field(default_factory=list)
    service_requests: list = field(default_factory=list)


def traffic(now: dt.datetime) -> list[HourBar]:
    """Return requests per hour for the last 24 hours, both areas together.

    Args:
        now: The current time.

    Returns:
        24 bars, oldest first; hours without requests are zero.
    """
    end = now.replace(minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(hours=23)
    rows = {
        r["hour"]: r
        for r in RequestStat.objects.filter(hour__gte=start)
        .values("hour")
        .annotate(n=Sum("requests"), ms=Sum("total_ms"), err=Sum("server_errors"))
    }
    peak = max((r["n"] for r in rows.values()), default=0)
    bars = []
    for i in range(24):
        hour = start + dt.timedelta(hours=i)
        r = rows.get(hour)
        n = r["n"] if r else 0
        bars.append(
            HourBar(
                hour=timezone.localtime(hour),
                requests=n,
                avg_ms=round(r["ms"] / n) if r and n else 0,
                errors=r["err"] if r else 0,
                height=round(n * 100 / peak) if peak else 0,
            )
        )
    return bars


def health() -> Health:
    """Take the live checks: database round trip, size and connections.

    Returns:
        The checks; size and connections fall back to "unknown"/0 when the
        database role may not read them.
    """
    with connection.cursor() as cur:
        start = time.perf_counter()
        cur.execute("SELECT 1")
        db_ms = (time.perf_counter() - start) * 1000
        try:
            cur.execute("SELECT pg_size_pretty(pg_database_size(current_database()))")
            size = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
            conns = cur.fetchone()[0]
        except Exception:  # pragma: no cover - restricted roles
            size, conns = "unknown", 0
    return Health(
        db_ms=round(db_ms, 1),
        db_size=size,
        connections=conns,
        version=str(settings.LEDGERAX_VERSION),
        env=str(settings.LEDGERAX_ENV),
    )


def overview() -> Overview:
    """Collect the platform overview.

    Returns:
        The figures, lists and chart data.
    """
    from ledgerax.billing.models import SubscriptionInvoice
    from ledgerax.billing.services import receivables
    from ledgerax.modules.models import ServiceRequest
    from ledgerax.signup.models import JoinRequest
    from ledgerax.tenancy.models import Account, AccountUser

    now = timezone.now()
    day, week, month = (now - dt.timedelta(days=d) for d in (1, 7, 30))
    accounts = Account.objects.aggregate(
        new=Count("pk", filter=Q(created_at__gte=month, is_demo=False)),
        new_demo=Count("pk", filter=Q(created_at__gte=month, is_demo=True)),
        real=Count("pk", filter=Q(is_demo=False)),
        paying=Count("pk", filter=Q(is_demo=False, plan__monthly_price__gt=0)),
        revenue=Sum("plan__monthly_price", filter=Q(is_demo=False)),
    )
    logins = AuditEvent.objects.filter(created_at__gte=day).aggregate(
        ok=Count("pk", filter=Q(action="login")),
        failed=Count("pk", filter=Q(action="login_failed")),
    )
    errors = ErrorEvent.objects.aggregate(
        d=Count("pk", filter=Q(created_at__gte=day)),
        w=Count("pk", filter=Q(created_at__gte=week)),
    )
    stats = RequestStat.objects.filter(hour__gte=day).aggregate(
        n=Sum("requests"), ms=Sum("total_ms"), slow=Sum("slow")
    )
    requests = stats["n"] or 0
    users = (
        AccountUser.objects.filter(account=OuterRef("pk"))
        .order_by()
        .values("account_id")
        .annotate(n=Count("pk"))
        .values("n")
    )
    return Overview(
        new_customers=accounts["new"],
        new_customers_demo=accounts["new_demo"],
        customers=accounts["real"],
        sign_ins=logins["ok"],
        failed_sign_ins=logins["failed"],
        errors_24h=errors["d"],
        errors_7d=errors["w"],
        requests_24h=requests,
        avg_ms_24h=round((stats["ms"] or 0) / requests) if requests else 0,
        slow_24h=stats["slow"] or 0,
        open_requests=ServiceRequest.objects.filter(status=ServiceRequest.Status.OPEN).count(),
        pending_joins=JoinRequest.objects.filter(status=JoinRequest.Status.PENDING).count(),
        plan_revenue=accounts["revenue"] or Decimal(0),
        paying=accounts["paying"],
        money=receivables(),
        overdue_invoices=list(
            SubscriptionInvoice.objects.filter(
                status=SubscriptionInvoice.Status.OPEN, due_on__lt=timezone.localdate()
            )
            .select_related("account")
            .order_by("due_on")[:5]
        ),
        traffic=traffic(now),
        health=health(),
        latest_errors=list(ErrorEvent.objects.select_related("user")[:5]),
        recent_sign_ins=list(
            AuditEvent.objects.filter(action__in=["login", "login_failed"]).select_related("actor")[
                :6
            ]
        ),
        newest_customers=list(
            Account.objects.select_related("plan")
            .annotate(n_users=Subquery(users, output_field=IntegerField()))
            .order_by("-created_at")[:5]
        ),
        service_requests=list(
            ServiceRequest.objects.filter(status=ServiceRequest.Status.OPEN)
            .select_related("company")
            .order_by("created_at")[:5]
        ),
    )
