"""Platform admin, customer admin and users; read-only "log in as" sessions."""

import importlib

import pytest

from ledgerax.core.models import AuditEvent
from ledgerax.tenancy import impersonation
from ledgerax.tenancy.admins import LastAdminError, admin_candidate, set_customer_admin
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User


@pytest.fixture
def platform_admin(db):
    return User.objects.create_superuser("info@forcelocker.com", "platform-pass-123")


# --- Platform area -----------------------------------------------------------


def test_platform_admin_sees_only_platform(client, platform_admin):
    client.force_login(platform_admin)
    resp = client.get("/")
    assert resp.status_code == 302 and resp["Location"] == "/platform/"
    assert client.get("/companies/").status_code == 302
    assert client.get("/platform/").status_code == 200


def test_old_admin_url_redirects(client, db):
    resp = client.get("/admin/tenancy/")
    assert resp.status_code == 302 and resp["Location"] == "/platform/"


def test_customer_user_cannot_open_platform(client, two_tenants):
    client.force_login(two_tenants["alice"])
    resp = client.get("/platform/")
    assert resp.status_code == 302 and "/platform/login/" in resp["Location"]


def test_platform_has_plans_and_customers(client, platform_admin):
    client.force_login(platform_admin)
    html = client.get("/platform/").content.decode()
    assert "Pricing plans" in html and "Customer accounts" in html
    assert "Customers · log in as" in html
    assert client.get("/platform/plans/plan/add/").status_code == 200


def test_adding_account_on_platform_creates_no_extra_user(client, platform_admin):
    client.force_login(platform_admin)
    users_before = User.objects.count()
    resp = client.post(
        "/platform/tenancy/account/add/",
        {
            "name": "David Group",
            "slug": "david-group",
            # Inline prefixes: the tenant FKs have no reverse accessor.
            "-1-TOTAL_FORMS": "0",
            "-1-INITIAL_FORMS": "0",
            "-2-TOTAL_FORMS": "0",
            "-2-INITIAL_FORMS": "0",
        },
    )
    assert resp.status_code == 302, resp.content.decode()[:2000]
    assert Account.objects.filter(name="David Group").exists()
    assert User.objects.count() == users_before


# --- Customer admin logins ----------------------------------------------------


def test_customer_admin_is_chosen_from_existing_users(two_tenants):
    t = two_tenants
    acme_link = AccountUser.objects.get(account=t["acme"], user=t["alice"])
    bob_link = AccountUser.objects.get(account=t["acme"], user=t["bob"])
    # Alice owns both Acme companies, so she is the suggestion.
    assert admin_candidate(t["acme"], exclude=set()) == acme_link
    assert admin_candidate(t["acme"], exclude={t["alice"].pk}) == bob_link
    set_customer_admin(t["acme"], bob_link, True)
    set_customer_admin(t["acme"], acme_link, False)
    with pytest.raises(LastAdminError):
        set_customer_admin(t["acme"], bob_link, False)
    with pytest.raises(ValueError, match="not part"):
        set_customer_admin(t["beta"], bob_link, True)


def test_migration_replaces_generated_admin_logins(two_tenants):
    t = two_tenants
    AccountUser.objects.filter(account=t["acme"]).update(is_admin=False)
    generated = User.objects.create_user(
        "admin@acme.com", None, first_name="Admin", last_name="Acme", is_demo=False
    )
    AccountUser.objects.create(account=t["acme"], user=generated, is_admin=True)
    Membership.objects.create(company=t["acme_hold"], user=generated, role="owner")
    # A lone generated admin stays: the account has nobody else to take over.
    lonely = Account.objects.create(name="Lonely")
    only = User.objects.create_user(
        "admin@lonely.com", None, first_name="Admin", last_name="Lonely"
    )
    AccountUser.objects.create(account=lonely, user=only, is_admin=True)
    migration = importlib.import_module(
        "ledgerax.tenancy.migrations.0008_existing_user_as_customer_admin"
    )
    migration._replace_generated_admins(Account, AccountUser)
    assert not User.objects.filter(pk=generated.pk).exists()
    assert AccountUser.objects.get(account=t["acme"], user=t["alice"]).is_admin
    assert not AccountUser.objects.get(account=t["acme"], user=t["bob"]).is_admin
    assert AccountUser.objects.get(account=t["beta"], user=t["carol"]).is_admin
    assert User.objects.filter(pk=only.pk).exists()


def test_migration_moves_platform_admin_out_of_accounts(two_tenants, platform_admin):
    t = two_tenants
    AccountUser.objects.create(account=t["acme"], user=platform_admin, is_admin=True)
    Membership.objects.create(company=t["acme_hold"], user=platform_admin, role="owner")
    migration = importlib.import_module("ledgerax.tenancy.migrations.0007_customer_admins")
    migration._move_admins(Account, AccountUser, Membership, User)
    assert not AccountUser.objects.filter(user=platform_admin).exists()
    assert not Membership.objects.filter(user=platform_admin).exists()
    admin = User.objects.get(email="admin@acme.com")
    assert AccountUser.objects.get(account=t["acme"], user=admin).is_admin
    assert Membership.objects.get(company=t["acme_hold"], user=admin).role == "owner"
    assert User.objects.filter(email="admin@beta.com").exists()


# --- Platform "log in as" -------------------------------------------------------


def test_platform_login_as_is_read_only_and_recorded(client, two_tenants, platform_admin):
    t = two_tenants
    client.force_login(platform_admin)
    html = client.get("/platform/login-as/?q=bob@").content.decode()
    assert "Acme" in html and "Beta" not in html
    html = client.get(f"/platform/login-as/account/{t['acme'].pk}/").content.decode()
    assert "Acme Ops B.V." in html and "bob@example.com" in html and "Member" in html
    assert "Customer admin" in html and "alice@example.com" in html
    resp = client.post(f"/platform/login-as/{t['bob'].pk}/", {"company": t["acme_ops"].pk})
    assert resp.status_code == 302 and resp["Location"] == "/"
    html = client.get("/").content.decode()
    assert "Read-only session" in html and "bob@example.com" in html
    assert "New invoice" not in html  # write buttons are hidden
    assert "Acme Ops B.V." in html
    # Writes are refused before they reach the view.
    ops = t["acme_ops"]
    resp = client.post("/settings/company/", {"name": "Hacked B.V."}, follow=True)
    assert "read-only session" in resp.content.decode()
    ops.refresh_from_db()
    assert ops.name == "Acme Ops B.V."
    # The platform area itself still works as the platform admin.
    assert client.get("/platform/").status_code == 200
    resp = client.post("/login-as/stop/")
    assert resp["Location"] == "/platform/login-as/"
    assert client.get("/").status_code == 302  # back to platform only
    actions = list(AuditEvent.objects.filter(account=t["acme"]).values_list("action", flat=True))
    assert "login_as.start" in actions and "login_as.stop" in actions
    event = AuditEvent.objects.filter(account=t["acme"], action="login_as.start").get()
    assert event.actor_id == platform_admin.pk and "Platform support" in event.summary


def test_platform_login_as_can_be_switched_off(client, settings, two_tenants, platform_admin):
    client.force_login(platform_admin)
    client.post(f"/platform/login-as/{two_tenants['bob'].pk}/")
    settings.LEDGERAX_PLATFORM_LOGIN_AS = False
    html = client.get(f"/platform/login-as/account/{two_tenants['acme'].pk}/").content.decode()
    assert "Log in as (read-only)" not in html
    assert client.post(f"/platform/login-as/{two_tenants['bob'].pk}/").status_code == 404
    # A running session ends on the next request.
    assert client.get("/").status_code == 302
    assert impersonation.SESSION_KEY not in client.session


def test_prod_switches_platform_login_as_off_by_default():
    import config.settings.prod as prod

    importlib.reload(prod)
    assert prod.LEDGERAX_PLATFORM_LOGIN_AS is False


def test_platform_cannot_log_in_as_another_platform_admin(client, platform_admin):
    other = User.objects.create_superuser("ops@forcelocker.com", "platform-pass-456")
    client.force_login(platform_admin)
    assert client.post(f"/platform/login-as/{other.pk}/").status_code == 403


def test_orm_writes_fail_inside_read_only_request(two_tenants):
    token = impersonation.read_only.set(True)
    try:
        with pytest.raises(impersonation.ReadOnlySessionError):
            Company.objects.create(account=two_tenants["acme"], name="Nope B.V.")
    finally:
        impersonation.read_only.reset(token)


def test_sign_out_during_session_ends_it(client, two_tenants, platform_admin):
    client.force_login(platform_admin)
    client.post(f"/platform/login-as/{two_tenants['bob'].pk}/")
    client.post("/logout/")
    assert AuditEvent.objects.filter(action="login_as.stop").exists()
    assert AuditEvent.objects.filter(action="logout", actor=platform_admin).exists()


# --- Customer admin -----------------------------------------------------------------


def test_customer_admin_logs_in_as_own_user_only(client, two_tenants):
    t = two_tenants
    # Bob also belongs to Beta; Alice's session must never show Beta.
    AccountUser.objects.create(account=t["beta"], user=t["bob"])
    Membership.objects.create(company=t["beta_co"], user=t["bob"], role="member")
    client.force_login(t["alice"])
    assert client.post(f"/users/{t['carol'].pk}/login-as/").status_code == 404
    resp = client.post(f"/users/{t['bob'].pk}/login-as/")
    assert resp["Location"] == "/"
    html = client.get("/").content.decode()
    assert "Read-only session" in html and "Beta B.V." not in html
    resp = client.post("/switch-company/", {"company_id": t["beta_co"].pk}, follow=True)
    assert "have access to that company" in resp.content.decode()
    assert client.get(f"/companies/{t['beta_co'].pk}/").status_code == 404
    # Bob is not an admin, so the session can't manage users.
    assert client.get("/users/").status_code == 403
    resp = client.post("/login-as/stop/")
    assert resp["Location"] == "/users/"
    assert AuditEvent.objects.filter(account=t["acme"], action="login_as.stop").exists()
    assert not AuditEvent.objects.filter(account=t["beta"], action="login_as.start").exists()


def test_users_screen_is_for_customer_admins(client, two_tenants):
    client.force_login(two_tenants["bob"])
    assert client.get("/users/").status_code == 403
    assert client.get("/users/invite/").status_code == 403
    client.force_login(two_tenants["alice"])
    html = client.get("/users/").content.decode()
    assert "bob@example.com" in html and "carol@example.com" not in html


def test_invite_new_user_with_role_per_company(client, two_tenants, mailoutbox):
    t = two_tenants
    client.force_login(t["alice"])
    resp = client.post(
        "/users/invite/",
        {
            "email": "Dave@Example.com",
            "first_name": "Dave",
            f"role_{t['acme_ops'].pk}": "accountant",
            f"role_{t['acme_hold'].pk}": "",
        },
    )
    assert resp.status_code == 302
    dave = User.objects.get(email="dave@example.com")
    assert not dave.has_usable_password()
    assert list(Membership.objects.filter(user=dave).values_list("company__name", "role")) == [
        ("Acme Ops B.V.", "accountant")
    ]
    assert not AccountUser.objects.get(user=dave).is_admin
    assert len(mailoutbox) == 1 and mailoutbox[0].to == ["dave@example.com"]
    link = next(line for line in mailoutbox[0].body.splitlines() if "/accept-invite/" in line)
    client.logout()
    resp = client.get(link.replace("http://testserver", ""), follow=True)
    assert "Choose your password" in resp.content.decode()
    resp = client.post(
        resp.redirect_chain[-1][0],
        {"new_password1": "Correct-horse-42!", "new_password2": "Correct-horse-42!"},
    )
    assert resp.status_code == 302
    assert client.login(username="dave@example.com", password="Correct-horse-42!")
    html = client.get("/companies/").content.decode()
    assert "Acme Ops B.V." in html
    assert f'/companies/{t["acme_hold"].pk}/"' not in html


def test_invite_refuses_platform_admin_and_existing_member(client, two_tenants, platform_admin):
    client.force_login(two_tenants["alice"])
    for email in ("info@forcelocker.com", "bob@example.com"):
        resp = client.post("/users/invite/", {"email": email})
        assert resp.status_code == 200
    assert not AccountUser.objects.filter(user=platform_admin).exists()


def test_edit_roles_and_keep_one_admin(client, two_tenants):
    t = two_tenants
    client.force_login(t["alice"])
    resp = client.post(
        f"/users/{t['bob'].pk}/",
        {f"role_{t['acme_hold'].pk}": "read_only", f"role_{t['acme_ops'].pk}": ""},
    )
    assert resp.status_code == 302
    assert list(Membership.objects.filter(user=t["bob"]).values_list("company", "role")) == [
        (t["acme_hold"].pk, "read_only")
    ]
    resp = client.post(f"/users/{t['alice'].pk}/", {"is_admin": ""})
    assert "at least one customer admin" in resp.content.decode()
    assert AccountUser.objects.get(account=t["acme"], user=t["alice"]).is_admin


def test_remove_user(client, two_tenants):
    t = two_tenants
    client.force_login(t["alice"])
    client.post(f"/users/{t['bob'].pk}/remove/")
    assert not AccountUser.objects.filter(user=t["bob"]).exists()
    assert not Membership.objects.filter(user=t["bob"]).exists()
    assert User.objects.filter(pk=t["bob"].pk).exists()
    client.post(f"/users/{t['alice'].pk}/remove/")
    assert AccountUser.objects.filter(user=t["alice"]).exists()
    assert client.post(f"/users/{t['carol'].pk}/remove/").status_code == 404


# --- Companies screen ----------------------------------------------------------------


def test_member_sees_only_assigned_companies(client, two_tenants):
    t = two_tenants
    client.force_login(t["bob"])
    html = client.get("/companies/").content.decode()
    assert "Acme Ops B.V." in html and "Beta B.V." not in html
    assert "New company" not in html
    assert client.get(f"/companies/{t['acme_ops'].pk}/").status_code == 200
    assert client.get(f"/companies/{t['acme_hold'].pk}/").status_code == 404
    assert client.get(f"/companies/{t['acme_ops'].pk}/edit/").status_code == 403
    assert client.get("/companies/new/").status_code == 403


def test_customer_admin_adds_and_edits_companies(client, two_tenants):
    from ledgerax.books.models import LedgerAccount

    t = two_tenants
    client.force_login(t["alice"])
    new = {
        "name": "Acme Labs B.V.",
        "legal_form": "bv",
        "fiscal_year_start_month": "1",
        "parent": t["acme_hold"].pk,
        "ownership_percentage": "100",
        "vat_status": "charges",
        "sells_to_customers": "on",
    }
    resp = client.post("/companies/new/", new)
    assert "a BV can have employees or none" in resp.content.decode()  # must be answered
    resp = client.post("/companies/new/", {**new, "has_employees": "no"})
    assert resp.status_code == 302, resp.content.decode()[:3000]
    labs = Company.objects.get(name="Acme Labs B.V.")
    assert labs.account == t["acme"] and labs.parent == t["acme_hold"]
    assert LedgerAccount.objects.filter(company=labs).exists()
    resp = client.post(
        f"/companies/{labs.pk}/edit/",
        {
            "name": "Acme Labs B.V.",
            "legal_form": "bv",
            "fiscal_year_start_month": "7",
            "vat_status": "charges",
        },
    )
    assert resp.status_code == 302
    labs.refresh_from_db()
    assert labs.fiscal_year_start_month == 7
    resp = client.post(
        f"/companies/{labs.pk}/edit/",
        {
            "name": "Acme Ops B.V.",
            "legal_form": "bv",
            "fiscal_year_start_month": "1",
            "vat_status": "charges",
        },
    )
    assert "already has this name" in resp.content.decode()
    assert client.get(f"/companies/{t['beta_co'].pk}/").status_code == 404


def test_switcher_only_with_two_or_more_companies(client, two_tenants):
    t = two_tenants
    client.force_login(t["bob"])
    assert 'aria-label="Switch company"' not in client.get("/").content.decode()
    client.force_login(t["alice"])
    assert 'aria-label="Switch company"' in client.get("/").content.decode()


def test_every_screen_opens_in_a_read_only_session(client, books, platform_admin):
    from django.urls import reverse

    from ledgerax.web.navigation import NAVIGATION

    client.force_login(platform_admin)
    client.post(f"/platform/login-as/{books['bob'].pk}/")
    for section in NAVIGATION:
        for item in section.items:
            url = reverse(item.url_name) if item.url_name else f"/coming-soon/{item.slug}/"
            resp = client.get(url, follow=True)
            assert resp.status_code in {200, 403}, url
            if item.url_name and not item.admin_only and not item.payroll_only:
                assert resp.status_code == 200, url
            if resp.status_code == 200:
                assert "Read-only session" in resp.content.decode(), url


def test_platform_admin_sets_customer_admin(client, two_tenants, platform_admin):
    t = two_tenants
    client.force_login(platform_admin)
    url = f"/platform/login-as/account/{t['acme'].pk}/admin/"
    client.post(f"{url}{t['bob'].pk}/", {"is_admin": "1"})
    assert AccountUser.objects.get(account=t["acme"], user=t["bob"]).is_admin
    client.post(f"{url}{t['alice'].pk}/", {"is_admin": "0"})
    assert not AccountUser.objects.get(account=t["acme"], user=t["alice"]).is_admin
    resp = client.post(f"{url}{t['bob'].pk}/", {"is_admin": "0"}, follow=True)
    assert "at least one customer admin" in resp.content.decode()
    assert client.post(f"{url}{t['carol'].pk}/", {"is_admin": "1"}).status_code == 404
    client.force_login(t["alice"])
    assert client.post(f"{url}{t['alice'].pk}/", {"is_admin": "1"}).status_code == 302
    assert not AccountUser.objects.get(account=t["acme"], user=t["alice"]).is_admin


def test_account_without_admin_shows_suggestion(client, two_tenants, platform_admin):
    t = two_tenants
    AccountUser.objects.filter(account=t["acme"]).update(is_admin=False)
    client.force_login(platform_admin)
    html = client.get(f"/platform/login-as/account/{t['acme'].pk}/").content.decode()
    assert "no customer admin yet" in html and "Suggested: " in html and "alice@example.com" in html
