"""The three agreed plans exist as data and can be checked for features."""

from ledgerax.plans.models import Feature, Plan, default_plan, plan_has_feature


def test_three_plans_each_include_the_lower_one(db):
    core, advanced, enterprise = (
        Plan.objects.get(code=c) for c in ("core", "advanced", "enterprise")
    )
    assert (core.max_companies, core.max_users) == (1, 2)
    assert (advanced.max_companies, advanced.max_users) == (5, 10)
    assert (enterprise.max_companies, enterprise.max_users) == (None, None)
    core_f = set(core.features.values_list("code", flat=True))
    adv_f = set(advanced.features.values_list("code", flat=True))
    ent_f = set(enterprise.features.values_list("code", flat=True))
    assert core_f < adv_f < ent_f
    assert {"invoices", "vat_return", "bank_import", "ai_assistant"} <= core_f
    assert {"vat_unity", "group_structure", "accountant_access"} <= adv_f - core_f
    assert {"payroll", "peppol", "audit_log"} <= ent_f - adv_f


def test_core_is_the_default_for_sign_ups(db):
    assert default_plan() == Plan.objects.get(code="core")


def test_unbuilt_features_are_listed_but_not_available(db):
    core = Plan.objects.get(code="core")
    assert not Feature.objects.get(code="ai_assistant").is_available
    assert core.features.filter(code="ai_assistant").exists()
    assert not plan_has_feature(core, "ai_assistant")
    assert plan_has_feature(core, "invoices")
    assert not plan_has_feature(core, "vat_unity")
    assert not plan_has_feature(None, "invoices")


def test_platform_admin_can_edit_features(client, db):
    from ledgerax.users.models import User

    client.force_login(User.objects.create_superuser("info@forcelocker.com", "platform-pass-123"))
    html = client.get("/platform/plans/feature/").content.decode()
    assert "AI assistant" in html and "Salary and DGA payroll" in html
    assert client.get("/platform/plans/plan/").status_code == 200


def _on_plan(account, code):
    from ledgerax.tenancy.models import Account

    Account.objects.filter(pk=account.pk).update(plan=Plan.objects.get(code=code))
    account.refresh_from_db()


def test_customer_admin_upgrades_and_downgrades(client, two_tenants):
    t = two_tenants
    _on_plan(t["acme"], "core")
    client.force_login(t["alice"])
    page = client.get("/settings/plan/").content.decode()
    assert "Upgrade to Advanced" in page and "Coming soon" in page
    client.post("/settings/plan/", {"plan": "advanced"})
    t["acme"].refresh_from_db()
    assert t["acme"].plan.code == "advanced"
    resp = client.post("/settings/plan/", {"plan": "core"}, follow=True)
    t["acme"].refresh_from_db()
    assert t["acme"].plan.code == "core"
    assert "over its limits" in resp.content.decode()  # 2 companies on a 1-company plan


def test_only_customer_admins_change_plan(client, two_tenants):
    client.force_login(two_tenants["bob"])
    assert client.get("/settings/plan/").status_code == 403
    assert client.post("/settings/plan/", {"plan": "enterprise"}).status_code == 403


def test_platform_admin_mailed_once_at_80_percent(client, two_tenants):
    from django.core import mail

    from ledgerax.users.models import User

    User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")
    t = two_tenants
    _on_plan(t["acme"], "enterprise")
    client.force_login(t["alice"])
    client.post("/settings/plan/", {"plan": "core"})  # 2 companies, 2 users on Core
    alerts = [m for m in mail.outbox if "80%" in m.subject]
    assert len(alerts) == 1 and alerts[0].to == ["info@forcelocker.com"]
    assert "users 2 of 2" in alerts[0].body
    # Same usage again: no second e-mail.
    from ledgerax.core.rls import tenant_context
    from ledgerax.plans.usage import check_plan_alert

    t["acme"].refresh_from_db()
    with tenant_context(t["acme"].pk, t["alice"].pk):
        assert check_plan_alert(t["acme"]) is False
