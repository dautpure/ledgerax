"""Users see only their own account and the companies they may open."""

from ledgerax.tenancy.context import resolve


def login(client, user):
    client.force_login(user)


def test_member_sees_only_their_company(client, two_tenants):
    t = two_tenants
    login(client, t["bob"])
    html = client.get("/").content.decode()
    assert "Acme Ops B.V." in html
    # The holding is only shown as Acme Ops' parent, never as a company to open;
    # with a single company there is no switcher at all.
    assert f'name="company_id" value="{t["acme_hold"].pk}"' not in html
    assert 'aria-label="Switch company"' not in html
    assert "Beta B.V." not in html


def test_account_admin_sees_every_company_in_account(two_tenants):
    t = two_tenants
    ctx = resolve(t["alice"], None)
    assert ctx.is_account_admin
    assert [c.name for c in ctx.companies] == ["Acme Holding B.V.", "Acme Ops B.V."]


def test_switch_to_company_without_access_is_refused(client, two_tenants):
    t = two_tenants
    login(client, t["bob"])
    resp = client.post("/switch-company/", {"company_id": t["acme_hold"].pk}, follow=True)
    assert "have access to that company" in resp.content.decode()
    resp = client.post("/switch-company/", {"company_id": t["beta_co"].pk}, follow=True)
    assert "Beta B.V." not in resp.content.decode().replace("have access", "")


def test_switch_company(client, two_tenants):
    t = two_tenants
    login(client, t["alice"])
    resp = client.post("/switch-company/", {"company_id": t["acme_ops"].pk, "next": "/activity/"})
    assert resp.status_code == 302 and resp["Location"] == "/activity/"
    assert client.session["active_company_id"] == t["acme_ops"].pk


def test_switch_rejects_offsite_next(client, two_tenants):
    t = two_tenants
    login(client, t["alice"])
    resp = client.post(
        "/switch-company/", {"company_id": t["acme_ops"].pk, "next": "https://evil.test/"}
    )
    assert resp["Location"] == "/"


def test_activity_log_shows_only_own_account(client, two_tenants):
    t = two_tenants
    login(client, t["carol"])
    html = client.get("/activity/").content.decode()
    assert "Beta B.V." in html
    assert "Acme" not in html


def test_user_without_account(client, db):
    from ledgerax.users.models import User

    user = User.objects.create_user("lonely@example.com", "x" * 14)
    client.force_login(user)
    assert "not part of an account yet" in client.get("/").content.decode()


def test_anonymous_is_redirected_to_login(client, db):
    resp = client.get("/")
    assert resp.status_code == 302 and resp["Location"].startswith("/login/")


def test_coming_soon_pages(client, two_tenants):
    login(client, two_tenants["alice"])
    assert "phase 5" in client.get("/coming-soon/payroll/").content.decode()
    assert client.get("/coming-soon/compliance/").url == "/compliance/"
    assert client.get("/coming-soon/nope/").status_code == 404
