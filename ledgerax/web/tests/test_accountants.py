"""Accountants: inviting one, what the read-only role may do, several clients, plan count."""

import pytest
from django.urls import reverse

from ledgerax.core.rls import tenant_context
from ledgerax.plans.usage import usage
from ledgerax.tenancy.context import resolve
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User
from ledgerax.web.navigation import NAVIGATION


@pytest.fixture
def accountant(books):
    """An outside accountant who may only look at Acme Ops and Beta."""
    user = User.objects.create_user("jasper@example.com", "pass-word-123")
    for company in (books["acme_ops"], books["beta_co"]):
        AccountUser.objects.create(account=company.account, user=user)
        Membership.objects.create(company=company, user=user, role="accountant_read")
    return user


def test_invite_is_read_only_by_default(client, two_tenants, mailoutbox):
    t = two_tenants
    client.force_login(t["alice"])
    html = client.get("/users/invite-accountant/").content.decode()
    assert "Look only" in html and "does not count as a user" in html
    assert 'value="accountant_read"' in html
    resp = client.post(
        "/users/invite-accountant/",
        {"email": "Jasper@Example.com", "role": "accountant_read", "companies": t["acme_ops"].pk},
    )
    assert resp.status_code == 302
    user = User.objects.get(email="jasper@example.com")
    assert list(Membership.objects.filter(user=user).values_list("company", "role")) == [
        (t["acme_ops"].pk, "accountant_read")
    ]
    assert not AccountUser.objects.get(user=user).is_admin
    assert "Acme Ops B.V.: Accountant (read-only)" in mailoutbox[0].body
    assert "/accept-invite/" in mailoutbox[0].body


def test_invite_checks_input(client, two_tenants):
    t = two_tenants
    client.force_login(t["alice"])
    url = "/users/invite-accountant/"
    data = {"email": "new@example.com", "role": "accountant_read", "companies": t["acme_ops"].pk}
    assert "Tick at least one" in client.post(url, {**data, "companies": []}).content.decode()
    # Another role, another customer's company, or someone who is already in.
    for wrong in (
        {"role": "owner"},
        {"companies": t["beta_co"].pk},
        {"email": "bob@example.com"},
    ):
        assert client.post(url, {**data, **wrong}).status_code == 200
    assert not User.objects.filter(email="new@example.com").exists()
    client.force_login(t["bob"])
    assert client.get(url).status_code == 403


def test_read_only_accountant_sees_payroll_but_changes_nothing(client, books, accountant):
    client.force_login(accountant)
    client.post("/switch-company/", {"company_id": books["acme_ops"].pk})
    for section in NAVIGATION:
        for item in section.items:
            if item.url_name and not item.admin_only:
                assert client.get(reverse(item.url_name), follow=True).status_code == 200, item.slug
    html = client.get("/").content.decode()
    assert "Pay runs" in html and "Accountant (read-only)" in html
    for name in ("books:entry_create", "crm:create", "payroll:employee_create"):
        assert client.post(reverse(name), {}).status_code == 403, name
    assert client.get("/users/").status_code == 403
    # The plain read-only role still has no payroll.
    Membership.objects.filter(user=accountant).update(role="read_only")
    assert "Pay runs" not in client.get("/").content.decode()


def test_accountant_switches_between_customers(client, books, accountant):
    client.force_login(accountant)
    html = client.get("/").content.decode()
    assert "Acme Ops B.V." in html and "Beta B.V." in html
    assert f'name="company_id" value="{books["acme_hold"].pk}"' not in html  # no role there
    client.post("/switch-company/", {"company_id": books["beta_co"].pk})
    assert client.get(f"/companies/{books['beta_co'].pk}/").status_code == 200
    assert client.get(f"/companies/{books['acme_ops'].pk}/").status_code == 404
    # A customer admin looking along sees only their own companies.
    client.force_login(books["alice"])
    client.post(f"/users/{accountant.pk}/login-as/")
    assert "Beta B.V." not in client.get("/").content.decode()


def test_other_clients_costs_one_query_however_many(books, accountant):
    def count():
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as ctx:
            resolve(accountant, None)
        return len(ctx)

    before = count()
    for n in range(3):
        account = Account.objects.create(name=f"Zeta {n}")
        company = Company.objects.create(account=account, name=f"Zeta {n} B.V.")
        AccountUser.objects.create(account=company.account, user=accountant)
        Membership.objects.create(company=company, user=accountant, role="accountant_read")
    assert count() == before
    assert len(resolve(accountant, None).other_clients) == 4


def test_accountants_are_free_unless_switched_off(books, accountant, settings):
    acme = books["acme"]
    with tenant_context(acme.pk, books["alice"].pk):
        assert (usage(acme).users, usage(acme).accountants) == (2, 1)
        # Someone who also does other work counts as a user.
        m = Membership.objects.create(company=books["acme_hold"], user=accountant, role="member")
        assert (usage(acme).users, usage(acme).accountants) == (3, 0)
        m.delete()
        settings.LEDGERAX_ACCOUNTANTS_FREE = False
        assert (usage(acme).users, usage(acme).accountants) == (3, 0)
