"""Platform admin console: section tree, section pages, log-in-as bar and rail."""

import datetime as dt
import re

import pytest
from django.contrib import admin
from django.core.cache import cache
from django.utils import timezone

from ledgerax.core import console
from ledgerax.core.models import AuditEvent
from ledgerax.modules.models import ServiceRequest
from ledgerax.users.models import User


@pytest.fixture
def platform_admin(db):
    cache.delete(console.COUNTS_CACHE_KEY)
    return User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")


def test_console_sections_cover_every_admin_model():
    placed = {label for s in console.SECTIONS for label in s.models}
    registered = {console.model_label(m) for m in admin.site._registry}
    assert registered - placed == set(), "place new admin models in console.SECTIONS"
    assert placed - registered == set(), "SECTIONS names a model the admin does not have"


def test_every_changelist_renders_as_a_section_page(client, two_tenants, platform_admin):
    client.force_login(platform_admin)
    for model in admin.site._registry:
        meta = model._meta
        resp = client.get(f"/platform/{meta.app_label}/{meta.model_name}/")
        assert resp.status_code == 200, meta.label
        html = resp.content.decode()
        assert 'class="lx-tree"' in html and 'class="lx-rail"' in html, meta.label
        assert "lx-figures" in html, meta.label


def test_tenancy_section_has_tabs_counts_and_figures(client, two_tenants, platform_admin):
    client.force_login(platform_admin)
    html = client.get("/platform/tenancy/account/").content.decode()
    assert "Section · Tenancy" in html
    # Sibling models as tabs, the open one marked.
    assert 'class="lx-tabs"' in html
    assert html.count('aria-current="page"') >= 2  # tree link + tab
    assert "Companies" in html and "Memberships" in html
    # Account list: account id, companies/users and status badge.
    acme = two_tenants["acme"]
    assert f"ACC-{acme.pk:03d}" in html
    assert "2 companies" in html
    assert "lx-badge-good" in html  # real accounts are active
    assert "Monthly plan revenue" in html


def test_overview_lists_sections_and_queues(client, two_tenants, platform_admin):
    ServiceRequest.objects.create(
        account=two_tenants["acme"], company=two_tenants["acme_ops"], subject="Payroll please"
    )
    client.force_login(platform_admin)
    html = client.get("/platform/").content.decode()
    for title in ("Support", "Tenancy", "Pricing plans", "Audit log"):
        assert f">{title}<" in html
    assert "Filter all" in html and "(press /)" in html
    assert "1 open" in html  # attention queue
    assert "+ Customer" in html  # quick add


def test_context_bar_picks_customer_and_views_as_user(client, two_tenants, platform_admin):
    t = two_tenants
    client.force_login(platform_admin)
    resp = client.get(
        "/platform/context/", {"account": t["acme"].pk, "next": "/platform/tenancy/company/"}
    )
    assert resp.status_code == 302 and resp["Location"] == "/platform/tenancy/company/"
    html = client.get("/platform/tenancy/company/").content.decode()
    assert "bob@example.com" in html  # users of the picked customer
    resp = client.post("/platform/view-as/", {"user": t["bob"].pk})
    assert resp.status_code == 302 and resp["Location"] == "/"
    assert AuditEvent.objects.filter(account=t["acme"], action="login_as.start").exists()


def test_context_bar_never_opens_a_user_of_another_customer(client, two_tenants, platform_admin):
    t = two_tenants
    client.force_login(platform_admin)
    client.get("/platform/context/", {"account": t["acme"].pk})
    assert client.post("/platform/view-as/", {"user": t["carol"].pk}).status_code == 404
    assert not AuditEvent.objects.filter(action="login_as.start").exists()


def test_context_bar_ignores_foreign_next(client, two_tenants, platform_admin):
    client.force_login(platform_admin)
    resp = client.get(
        "/platform/context/", {"account": two_tenants["acme"].pk, "next": "https://evil.example"}
    )
    assert resp["Location"] == "/platform/"


def test_view_as_respects_the_switch(client, settings, two_tenants, platform_admin):
    settings.LEDGERAX_PLATFORM_LOGIN_AS = False
    client.force_login(platform_admin)
    client.get("/platform/context/", {"account": two_tenants["acme"].pk})
    assert "Log in as is off" in client.get("/platform/").content.decode()
    assert client.post("/platform/view-as/", {"user": two_tenants["bob"].pk}).status_code == 404


def test_demo_box_only_where_demo_tools_are_on(client, settings, platform_admin):
    client.force_login(platform_admin)
    settings.LEDGERAX_DEMO_TOOLS_ENABLED = True
    assert "+ Generate" in client.get("/platform/").content.decode()
    settings.LEDGERAX_DEMO_TOOLS_ENABLED = False
    html = client.get("/platform/").content.decode()
    assert "+ Generate" not in html and "Development tools" not in html


def test_customer_users_cannot_open_the_console(client, two_tenants):
    client.force_login(two_tenants["alice"])
    assert client.get("/platform/context/").status_code == 302
    assert client.post("/platform/view-as/", {"user": two_tenants["bob"].pk}).status_code == 302


def test_requests_are_counted_per_hour(client, settings, platform_admin):
    from ledgerax.core import monitoring
    from ledgerax.core.models import RequestStat

    settings.LEDGERAX_MONITOR_FLUSH_SECONDS = 0
    monitoring.flush(force=True)
    RequestStat.objects.all().delete()
    client.get("/login/")
    client.force_login(platform_admin)
    client.get("/platform/")
    client.get("/healthz")  # never counted
    monitoring.flush(force=True)
    rows = {r.area: r for r in RequestStat.objects.all()}
    assert rows["app"].requests >= 1 and rows["platform"].requests >= 1
    assert rows["app"].total_ms >= 0 and rows["app"].server_errors == 0


def test_server_errors_are_recorded_and_shown(rf, client, platform_admin):
    from ledgerax.core import monitoring
    from ledgerax.core.models import ErrorEvent

    request = rf.post("/bank/import/?iban=NL00")
    request.user = platform_admin
    try:
        raise ValueError("bad CSV")
    except ValueError:
        monitoring.record_error(None, request=request)
    err = ErrorEvent.objects.get()
    assert err.exception == "ValueError" and err.path == "/bank/import/"  # no query string
    assert "test_console.py" in err.location
    client.force_login(platform_admin)
    html = client.get("/platform/").content.decode()
    assert "Latest server errors" in html and "ValueError" in html
    assert client.get("/platform/core/errorevent/").status_code == 200


def test_overview_is_a_dashboard_not_a_second_menu(client, two_tenants, platform_admin):
    client.force_login(platform_admin)
    html = client.get("/platform/").content.decode()
    for panel in (
        "New customers",
        "User sign-ins",
        "Server errors",
        "Traffic, last 24 hours",
        "System and database health",
        "Open service and join requests",
        "Recent sign-ins and audit feed",
        "Monthly plan revenue",
        "Refresh",
    ):
        assert panel in html
    assert "lx-sec-card" not in html  # the section cards moved to the left tree only


@pytest.mark.parametrize(
    ("period", "title", "bars"), [("7d", "Last 7 days", 7), ("30d", "Last 30 days", 30)]
)
def test_overview_period_picker(client, platform_admin, period, title, bars):
    client.force_login(platform_admin)
    response = client.get(f"/platform/?period={period}")
    html = response.content.decode()
    assert f"Traffic, {title.lower()}" in html
    assert f'value="{period}" selected' in html
    assert len(re.findall(r'<div class="lx-bar[ "]', html)) == bars
    assert "Today" in html  # the running day closes the axis


def test_overview_buckets_split_app_and_platform(platform_admin):
    from ledgerax.core import dashboard
    from ledgerax.core.models import RequestStat

    hour = timezone.now().replace(minute=0, second=0, microsecond=0)
    RequestStat.objects.create(hour=hour, area="app", requests=8, total_ms=800, server_errors=1)
    RequestStat.objects.create(hour=hour, area="platform", requests=2, total_ms=1200)
    RequestStat.objects.create(
        hour=hour - dt.timedelta(days=3), area="app", requests=5, total_ms=50
    )
    day = dashboard.overview("24h")
    assert (day.app_requests, day.platform_requests, day.peak) == (8, 2, 10)
    assert day.avg_ms == 200 and day.success_rate == "90" and not day.healthy
    assert day.buckets[-1].current and day.buckets[-1].app_height == 80
    week = dashboard.overview("7d")
    assert week.requests == 15 and len(week.buckets) == 7
    assert dashboard.overview("nonsense").period.key == "24h"


def test_overview_join_requests_and_feed(client, two_tenants, platform_admin):
    client.force_login(platform_admin)
    html = client.get("/platform/").content.decode()
    assert "No join requests waiting." in html or "Review pending join requests" in html
    assert "Customer impersonation" in html
    assert 'id="lx-context-user"' not in html  # the user list shows once a customer is picked


def test_sparkline_points():
    from ledgerax.core.dashboard import sparkline

    assert sparkline([]) == ""
    pts = sparkline([0, 5, 10], width=10, height=10).split()
    assert pts[0] == "0.0,8.0" and pts[-1] == "10.0,2.0"
