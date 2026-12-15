"""Figures for the platform overview at ``/platform/``.

The left tree already lists every section, so the overview shows how the
platform is doing over a chosen period (24 hours, 7 days or 30 days):
customers, sign-ins, errors, traffic and response times, service and join
requests, plan revenue and an audit feed. Everything is read with the platform RLS
bypass that the platform area runs under.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.conf import settings
from django.db import connection
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from ledgerax.core.models import AuditEvent, ErrorEvent, RequestStat

PERIODS: dict[str, tuple[str, int, int]] = {
    "24h": ("Last 24 hours", 24, 1),
    "7d": ("Last 7 days", 7, 24),
    "30d": ("Last 30 days", 30, 24),
}
"""Period key -> (label, number of buckets, hours per bucket)."""

FAST_MS = 300
"""An average under this many milliseconds counts as fast."""

SLOW_MS = 1000
"""An average from this many milliseconds counts as slow."""


@dataclass
class Bucket:
    """One hour or day in the overview charts.

    Attributes:
        start: Start of the bucket, in local time.
        app: Requests to the customer app.
        platform: Requests to the platform console.
        avg_ms: Average response time.
        errors: Server errors.
        sign_ins: Successful sign-ins.
        current: True for the bucket that is still running.
        app_height: Height of the app part as a percentage of the busiest bucket.
        platform_height: Height of the platform part, same scale.
        ms_height: Height of the response-time bar against the slowest bucket.
    """

    start: dt.datetime
    app: int = 0
    platform: int = 0
    avg_ms: int = 0
    errors: int = 0
    sign_ins: int = 0
    current: bool = False
    app_height: float = 0
    platform_height: float = 0
    ms_height: float = 8

    @property
    def requests(self) -> int:
        """Return all requests in the bucket.

        Returns:
            App plus platform requests.
        """
        return self.app + self.platform

    @property
    def speed(self) -> str:
        """Return how fast the bucket answered.

        Returns:
            ``"none"``, ``"good"``, ``"warn"`` or ``"bad"``.
        """
        if not self.requests:
            return "none"
        if self.avg_ms < FAST_MS:
            return "good"
        return "warn" if self.avg_ms < SLOW_MS else "bad"


@dataclass
class Period:
    """The time window the overview shows.

    Attributes:
        key: ``24h``, ``7d`` or ``30d``.
        label: Shown in the picker and the panel titles.
        start: First bucket start (UTC, aligned to the hour).
        step: Bucket size.
        count: Number of buckets.
    """

    key: str
    label: str
    start: dt.datetime
    step: dt.timedelta
    count: int

    @property
    def hourly(self) -> bool:
        """Return whether the buckets are hours.

        Returns:
            True for the 24-hour period.
        """
        return self.step == dt.timedelta(hours=1)

    @property
    def unit(self) -> str:
        """Return the bucket unit for labels.

        Returns:
            ``"hr"`` or ``"day"``.
        """
        return "hr" if self.hourly else "day"

    def index(self, moment: dt.datetime) -> int | None:
        """Return the bucket a moment falls in.

        Args:
            moment: An aware datetime.

        Returns:
            The bucket index, or None when outside the period.
        """
        i = int((moment - self.start) // self.step)
        return i if 0 <= i < self.count else None


def period(key: str | None, now: dt.datetime) -> Period:
    """Build the period for a picker value.

    Days start at local midnight, hours at the full hour.

    Args:
        key: ``24h``, ``7d`` or ``30d``; anything else means ``24h``.
        now: The current time.

    Returns:
        The period, ending with the bucket that holds ``now``.
    """
    key = key if key in PERIODS else "24h"
    label, count, hours = PERIODS[key]
    step = dt.timedelta(hours=hours)
    if hours == 1:
        last = now.replace(minute=0, second=0, microsecond=0)
    else:
        last = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return Period(key=key, label=label, start=last - step * (count - 1), step=step, count=count)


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
        period: The chosen time window.
        checked_at: When the figures were taken.
        new_customers: Real accounts created in the last 30 days.
        new_customers_prev: Real accounts created in the 30 days before.
        new_customers_demo: Demo accounts created in the last 30 days.
        customers: All real accounts.
        demo_customers: All demo accounts.
        customer_days: New accounts per day over the last 30 days (sparkline).
        sign_ins: Successful sign-ins in the period.
        failed_sign_ins: Failed sign-ins in the period.
        errors: Server errors in the period.
        errors_7d: Server errors in the last 7 days.
        requests: Requests in the period.
        app_requests: Requests to the customer app in the period.
        platform_requests: Requests to the platform console in the period.
        server_errors: Requests answered with a 5xx in the period.
        avg_ms: Average response time over the period.
        slow: Requests slower than a second.
        open_requests: Open service requests.
        pending_joins: Join requests waiting for a decision.
        plan_revenue: Monthly plan prices of real accounts summed.
        paying: Real accounts on a paid plan.
        money: Payments received, due and overdue
            (:class:`ledgerax.billing.services.Receivables`).
        overdue_invoices: The longest-overdue customer invoices.
        buckets: The period's hours or days, oldest first.
        health: Live checks.
        latest_errors: Server errors in the period, newest first.
        feed: The newest audit events (sign-ins and changes).
        newest_customers: The newest accounts, with user counts.
        service_requests: The oldest open service requests.
        join_requests: The oldest pending join requests.
    """

    period: Period
    checked_at: dt.datetime
    new_customers: int
    new_customers_prev: int
    new_customers_demo: int
    customers: int
    demo_customers: int
    sign_ins: int
    failed_sign_ins: int
    errors: int
    errors_7d: int
    open_requests: int
    pending_joins: int
    plan_revenue: Decimal
    paying: int
    customer_days: list[int] = field(default_factory=list)
    money: Any = None
    overdue_invoices: list = field(default_factory=list)
    buckets: list[Bucket] = field(default_factory=list)
    health: Health | None = None
    latest_errors: list[ErrorEvent] = field(default_factory=list)
    feed: list[AuditEvent] = field(default_factory=list)
    newest_customers: list = field(default_factory=list)
    service_requests: list = field(default_factory=list)
    join_requests: list = field(default_factory=list)

    @property
    def app_requests(self) -> int:
        """Return requests to the customer app in the period.

        Returns:
            The sum over all buckets.
        """
        return sum(b.app for b in self.buckets)

    @property
    def platform_requests(self) -> int:
        """Return requests to the platform console in the period.

        Returns:
            The sum over all buckets.
        """
        return sum(b.platform for b in self.buckets)

    @property
    def requests(self) -> int:
        """Return all requests in the period.

        Returns:
            App plus platform requests.
        """
        return self.app_requests + self.platform_requests

    @property
    def avg_ms(self) -> int:
        """Return the average response time over the period.

        Returns:
            Milliseconds, weighted by requests; 0 without requests.
        """
        n = self.requests
        return round(sum(b.avg_ms * b.requests for b in self.buckets) / n) if n else 0

    @property
    def peak(self) -> int:
        """Return the busiest bucket's request count.

        Returns:
            Requests in the busiest hour or day.
        """
        return max((b.requests for b in self.buckets), default=0)

    @property
    def success_rate(self) -> str:
        """Return the share of requests answered without a server error.

        Returns:
            A percentage with at most one decimal, ``"100"`` without traffic.
        """
        n = self.requests
        if not n:
            return "100"
        rate = Decimal(n - self.server_errors) * 100 / n
        text = f"{rate.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}"
        return text.removesuffix(".0")

    @property
    def customer_trend(self) -> int | None:
        """Return new customers against the 30 days before, in percent.

        Returns:
            The change in percent, or None when there were none before.
        """
        if not self.new_customers_prev:
            return None
        change = (self.new_customers - self.new_customers_prev) * 100
        return round(change / self.new_customers_prev)

    @property
    def healthy(self) -> bool:
        """Return whether the platform looks fine.

        Returns:
            False when there were server errors in the period, the success rate
            dropped under 99 % or the database answered slowly.
        """
        slow_db = self.health is not None and self.health.db_ms > 100
        return not self.errors and Decimal(self.success_rate) >= 99 and not slow_db

    @property
    def axis(self) -> list[tuple[float, str]]:
        """Return labels under the traffic chart.

        Returns:
            (left position in percent, label) pairs; the last one is "Now"
            or "Today".
        """
        n = len(self.buckets)
        if not n:
            return []
        every = {24: 6, 7: 1, 30: 7}.get(n, max(n // 4, 1))
        labels = []
        for i in range(0, n - 1, every):
            if n - 1 - i < every / 2:
                break
            start = self.buckets[i].start
            text = start.strftime("%H:00") if self.period.hourly else start.strftime("%-d %b")
            labels.append((round((i + 0.5) * 100 / n, 2), text))
        labels.append((round((n - 0.5) * 100 / n, 2), "Now" if self.period.hourly else "Today"))
        return labels

    server_errors: int = 0
    slow: int = 0


def sparkline(values: list[int | float], width: int = 96, height: int = 28) -> str:
    """Return SVG polyline points for a small trend line.

    Args:
        values: The series, oldest first.
        width: Drawing width in SVG units.
        height: Drawing height in SVG units.

    Returns:
        A ``points`` attribute value; a flat line along the bottom when all
        values are equal to zero.
    """
    if not values:
        return ""
    top = max(values) or 1
    if len(values) == 1:
        values = [values[0], values[0]]
    pad = 2
    step = width / (len(values) - 1)
    return " ".join(
        f"{i * step:.1f},{height - pad - (v / top) * (height - 2 * pad):.1f}"
        for i, v in enumerate(values)
    )


def buckets(p: Period, now: dt.datetime) -> tuple[list[Bucket], int, int]:
    """Fill the period's buckets with traffic, errors and sign-ins.

    Args:
        p: The period.
        now: The current time.

    Returns:
        The buckets, the period's 5xx responses and its slow requests.
    """
    out = [Bucket(start=timezone.localtime(p.start + p.step * i)) for i in range(p.count)]
    out[-1].current = True
    total_ms = [0] * p.count
    server_errors = slow = 0
    rows = RequestStat.objects.filter(hour__gte=p.start).values_list(
        "hour", "area", "requests", "total_ms", "server_errors", "slow"
    )
    for hour, area, n, ms, err5, slow_n in rows:
        i = p.index(hour)
        if i is None:
            continue
        b = out[i]
        if area == "platform":
            b.platform += n
        else:
            b.app += n
        total_ms[i] += ms
        server_errors += err5
        slow += slow_n
    for created in ErrorEvent.objects.filter(created_at__gte=p.start).values_list(
        "created_at", flat=True
    ):
        i = p.index(created)
        if i is not None:
            out[i].errors += 1
    for created in AuditEvent.objects.filter(created_at__gte=p.start, action="login").values_list(
        "created_at", flat=True
    ):
        i = p.index(created)
        if i is not None:
            out[i].sign_ins += 1
    peak = max((b.requests for b in out), default=0)
    for i, b in enumerate(out):
        b.avg_ms = round(total_ms[i] / b.requests) if b.requests else 0
    slowest = max((b.avg_ms for b in out), default=0)
    for b in out:
        if slowest and b.requests:
            b.ms_height = max(round(b.avg_ms * 100 / slowest, 1), 15)
        if peak:
            b.app_height = round(b.app * 100 / peak, 1)
            b.platform_height = round(b.platform * 100 / peak, 1)
    return out, server_errors, slow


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


def overview(period_key: str | None = None) -> Overview:
    """Collect the platform overview.

    Args:
        period_key: ``24h`` (default), ``7d`` or ``30d``; decides the window
            for sign-ins, errors, response times and traffic. New customers
            always compare the last 30 days with the 30 days before.

    Returns:
        The figures, lists and chart data.
    """
    from ledgerax.billing.models import SubscriptionInvoice
    from ledgerax.billing.services import receivables
    from ledgerax.modules.models import ServiceRequest
    from ledgerax.signup.models import JoinRequest
    from ledgerax.tenancy.models import Account, AccountUser

    now = timezone.now()
    p = period(period_key, now)
    week, month, two_months = (now - dt.timedelta(days=d) for d in (7, 30, 60))
    accounts = Account.objects.aggregate(
        new=Count("pk", filter=Q(created_at__gte=month, is_demo=False)),
        prev=Count("pk", filter=Q(created_at__gte=two_months, created_at__lt=month, is_demo=False)),
        new_demo=Count("pk", filter=Q(created_at__gte=month, is_demo=True)),
        real=Count("pk", filter=Q(is_demo=False)),
        demo=Count("pk", filter=Q(is_demo=True)),
        paying=Count("pk", filter=Q(is_demo=False, plan__monthly_price__gt=0)),
        revenue=Sum("plan__monthly_price", filter=Q(is_demo=False)),
    )
    today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    first_day = today - dt.timedelta(days=29)
    customer_days = [0] * 30
    for created in Account.objects.filter(created_at__gte=first_day).values_list(
        "created_at", flat=True
    ):
        i = (timezone.localtime(created).date() - first_day.date()).days
        if 0 <= i < 30:
            customer_days[i] += 1
    logins = AuditEvent.objects.filter(created_at__gte=p.start).aggregate(
        ok=Count("pk", filter=Q(action="login")),
        failed=Count("pk", filter=Q(action="login_failed")),
    )
    errors = ErrorEvent.objects.aggregate(
        p=Count("pk", filter=Q(created_at__gte=p.start)),
        w=Count("pk", filter=Q(created_at__gte=week)),
    )
    chart, server_errors, slow = buckets(p, now)
    users = (
        AccountUser.objects.filter(account=OuterRef("pk"))
        .order_by()
        .values("account_id")
        .annotate(n=Count("pk"))
        .values("n")
    )
    pending = JoinRequest.objects.filter(status=JoinRequest.Status.PENDING)
    return Overview(
        period=p,
        checked_at=now,
        new_customers=accounts["new"],
        new_customers_prev=accounts["prev"],
        new_customers_demo=accounts["new_demo"],
        customers=accounts["real"],
        demo_customers=accounts["demo"],
        customer_days=customer_days,
        sign_ins=logins["ok"],
        failed_sign_ins=logins["failed"],
        errors=errors["p"],
        errors_7d=errors["w"],
        server_errors=server_errors,
        slow=slow,
        open_requests=ServiceRequest.objects.filter(status=ServiceRequest.Status.OPEN).count(),
        pending_joins=pending.count(),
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
        buckets=chart,
        health=health(),
        latest_errors=list(
            ErrorEvent.objects.filter(created_at__gte=p.start).select_related("user")[:5]
        ),
        feed=list(
            AuditEvent.objects.select_related("actor", "account").order_by("-created_at")[:8]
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
        join_requests=list(
            pending.select_related("user", "company", "account").order_by("created_at")[:3]
        ),
    )
