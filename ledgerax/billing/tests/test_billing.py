"""Ledgerax's monthly invoices to its customers: amounts, numbering, status, isolation."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from ledgerax.billing import services
from ledgerax.billing.models import SubscriptionInvoice
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.plans.models import Plan
from ledgerax.users.models import User


@pytest.fixture
def priced(two_tenants):
    plan = Plan.objects.create(name="Pro", code="pro", monthly_price=Decimal("49.00"))
    for key in ("acme", "beta"):
        two_tenants[key].plan = plan
        two_tenants[key].save(update_fields=["plan"])
    return two_tenants


@pytest.fixture
def platform_admin(db):
    cache.clear()
    return User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")


def test_vat_rounds_half_up():
    assert services.vat_on(Decimal("49.00")) == Decimal("10.29")
    assert services.vat_on(Decimal("0.50")) == Decimal("0.11")  # 0.105 -> 0.11


def test_month_invoices_every_paying_account_once(priced):
    made = services.invoice_month(dt.date(2026, 12, 15))
    assert len(made) == 2
    inv = SubscriptionInvoice.objects.get(account=priced["acme"])
    assert inv.period == dt.date(2026, 12, 1)
    assert (inv.amount, inv.vat_amount, inv.total) == (
        Decimal("49.00"),
        Decimal("10.29"),
        Decimal("59.29"),
    )
    assert inv.due_on == inv.issued_on + dt.timedelta(days=14)
    assert inv.plan_name == "Pro" and inv.status == "open"
    numbers = sorted(SubscriptionInvoice.objects.values_list("number", flat=True))
    year = timezone.localdate().year
    assert numbers == [f"LXB-{year}-0001", f"LXB-{year}-0002"]
    # Running it again makes nothing new.
    assert services.invoice_month(dt.date(2026, 12, 1)) == []
    assert AuditEvent.objects.filter(action="billing.invoice").count() == 2


def test_free_plans_and_demo_accounts_are_not_billed(priced):
    priced["beta"].plan = Plan.objects.create(name="Free", code="free", monthly_price=0)
    priced["beta"].save(update_fields=["plan"])
    priced["acme"].is_demo = True
    priced["acme"].save(update_fields=["is_demo"])
    assert services.billable_accounts(dt.date(2026, 12, 1)) == []


def test_paid_overdue_and_void(priced):
    inv = services.create_invoice(
        priced["acme"], dt.date(2026, 11, 1), issued_on=dt.date(2026, 11, 1)
    )
    assert inv.is_overdue and inv.state == "overdue" and inv.days_late > 0
    r = services.receivables()
    assert r.overdue == Decimal("59.29") and r.overdue_count == 1
    assert services.mark_paid(inv, timezone.localdate(), "NL12 ref")
    assert inv.state == "paid" and not services.mark_paid(inv)
    r = services.receivables()
    assert r.received_30d == Decimal("59.29") and r.overdue_count == 0
    other = services.create_invoice(priced["beta"], dt.date(2026, 12, 1))
    assert services.void(other) and other.state == "void"
    # A voided month can be invoiced again.
    again = {a.pk for a in services.billable_accounts(dt.date(2026, 12, 1))}
    assert priced["beta"].pk in again


def test_one_live_invoice_per_account_per_month(priced):
    services.create_invoice(priced["acme"], dt.date(2026, 12, 1))
    with pytest.raises(IntegrityError), transaction.atomic():
        services.create_invoice(priced["acme"], dt.date(2026, 12, 20))


def test_customer_invoices_are_isolated(priced):
    services.invoice_month(dt.date(2026, 12, 1))
    with tenant_context(priced["beta"].pk):
        assert list(SubscriptionInvoice.objects.values_list("account_id", flat=True)) == [
            priced["beta"].pk
        ]


def test_customer_admin_sees_own_invoices_on_plan_page(client, priced):
    services.invoice_month(dt.date(2026, 12, 1))
    client.force_login(priced["alice"])  # customer admin of Acme
    html = client.get("/settings/plan/").content.decode()
    assert "Your invoices from Ledgerax" in html
    acme_inv = SubscriptionInvoice.objects.get(account=priced["acme"])
    beta_inv = SubscriptionInvoice.objects.get(account=priced["beta"])
    assert acme_inv.number in html and beta_inv.number not in html


def test_platform_creates_month_and_marks_paid(client, priced, platform_admin):
    client.force_login(platform_admin)
    html = client.get("/platform/billing/run/?month=2026-12").content.decode()
    assert "2 invoices for December 2026" in html
    resp = client.post("/platform/billing/run/", {"month": "2026-12"})
    assert resp.status_code == 302
    assert SubscriptionInvoice.objects.filter(period=dt.date(2026, 12, 1)).count() == 2
    ids = list(SubscriptionInvoice.objects.values_list("pk", flat=True))
    client.post(
        "/platform/billing/subscriptioninvoice/",
        {"action": "mark_paid_today", "_selected_action": ids},
    )
    assert SubscriptionInvoice.objects.filter(status="paid").count() == 2
    html = client.get("/platform/").content.decode()
    assert "Payments received" in html and "€ 118,58" in html


def test_customers_cannot_open_billing_run(client, priced):
    client.force_login(priced["alice"])
    assert client.get("/platform/billing/run/").status_code == 302
