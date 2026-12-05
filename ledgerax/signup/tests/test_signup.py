"""Self sign-up with a KvK number and the customer admin's decision."""

import re

import pytest
from django.core import mail

from ledgerax.core.rls import tenant_context
from ledgerax.signup import services
from ledgerax.signup.models import JoinRequest, Signup
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User

PASSWORD = "a-long-enough-passphrase-42"  # noqa: S105 (test fixture)


def _form(**overrides):
    data = {
        "first_name": "Mary",
        "last_name": "Jansen",
        "email": "mary@example.com",
        "kvk_number": "12345678",
        "company_name": "",
        "legal_form": "bv",
        "password1": PASSWORD,
        "password2": PASSWORD,
    }
    data.update(overrides)
    return data


def _confirm_link():
    body = str(mail.outbox[-1].body)
    found = re.search(r"https?://\S+/signup/confirm/\S+/", body)
    assert found is not None
    return found.group(0)


@pytest.fixture
def john_account(two_tenants):
    """Acme (alice is customer admin) with known KvK numbers on both companies."""
    t = two_tenants
    Company.objects.filter(pk=t["acme_hold"].pk).update(kvk_number="11111111")
    Company.objects.filter(pk=t["acme_ops"].pk).update(kvk_number="22222222")
    return t


def test_login_page_links_to_sign_up(client, db):
    assert "/signup/" in client.get("/login/").content.decode()


def test_new_kvk_needs_company_name(client, db):
    resp = client.post("/signup/", _form(kvk_number="87654321"))
    assert resp.status_code == 200
    assert "new to Ledgerax" in resp.content.decode()
    assert not User.objects.filter(email="mary@example.com").exists()


@pytest.mark.parametrize("kvk", ["1234", "abcdefgh", "123456789"])
def test_kvk_must_have_8_digits(client, db, kvk):
    resp = client.post("/signup/", _form(kvk_number=kvk, company_name="X B.V."))
    assert "8 digits" in resp.content.decode()


def test_existing_login_cannot_sign_up_again(client, john_account):
    resp = client.post("/signup/", _form(email="alice@example.com", kvk_number="11111111"))
    assert "already has a Ledgerax login" in resp.content.decode()


def test_new_kvk_starts_core_account_with_customer_admin(client, db):
    resp = client.post(
        "/signup/", _form(company_name="Jansen Advies B.V.", kvk_number="87 65 43 21")
    )
    assert resp.status_code == 302 and resp["Location"] == "/signup/sent/"
    user = User.objects.get(email="mary@example.com")
    assert not user.is_active
    assert client.login(username="mary@example.com", password=PASSWORD) is False
    assert "Jansen Advies B.V." in client.get("/signup/sent/").content.decode()

    link = _confirm_link()
    assert client.get(link).status_code == 200
    resp = client.post(link)
    assert resp.status_code == 302 and resp["Location"] == "/"
    account = Account.objects.get(name="Jansen Advies B.V.")
    assert account.plan is not None and account.plan.code == "core"
    company = Company.objects.get(account=account)
    assert company.kvk_number == "87654321"
    assert AccountUser.objects.get(account=account, user=user).is_admin
    assert Membership.objects.get(company=company, user=user).role == "owner"
    from ledgerax.books.models import LedgerAccount, TaxRate

    assert LedgerAccount.objects.filter(company=company).exists()
    assert TaxRate.objects.filter(company=company).exists()
    assert Signup.objects.get(user=user).status == "new_account"
    # Signed in and inside the new account.
    assert "Jansen Advies B.V." in client.get("/").content.decode()
    # The link works once.
    assert client.post(link).status_code == 400


def test_known_kvk_sends_request_to_customer_admin(client, john_account):
    resp = client.post("/signup/", _form(kvk_number="22222222"))
    assert resp.status_code == 302
    sent = client.get("/signup/sent/").content.decode()
    assert "Acme Ops B.V. already uses Ledgerax" in sent
    client.post(_confirm_link())
    jr = JoinRequest.objects.get(user__email="mary@example.com")
    assert jr.account == john_account["acme"] and jr.company == john_account["acme_ops"]
    assert jr.status == "pending"
    admin_mail = mail.outbox[-1]
    assert admin_mail.to == ["alice@example.com"]
    assert f"/users/requests/{jr.pk}/" in admin_mail.body
    # Mary sees a waiting page and nothing of Acme.
    page = client.get("/").content.decode()
    assert "waiting for approval" in page
    assert "Acme Holding" not in page


def _request(t):
    mary = User.objects.create_user("mary@example.com", PASSWORD, first_name="Mary")
    return JoinRequest.objects.create(account=t["acme"], user=mary, company=t["acme_ops"])


def test_admin_approves_and_picks_both_companies(client, john_account):
    t = john_account
    jr = _request(t)
    client.force_login(t["alice"])
    users_page = client.get("/users/").content.decode()
    assert "Requests to join" in users_page and "mary@example.com" in users_page
    page = client.get(f"/users/requests/{jr.pk}/").content.decode()
    assert "Acme Holding B.V." in page and "Acme Ops B.V." in page
    resp = client.post(
        f"/users/requests/{jr.pk}/",
        {
            "action": "approve",
            "companies": [str(t["acme_hold"].pk), str(t["acme_ops"].pk)],
            "role": "member",
        },
    )
    assert resp.status_code == 302
    jr.refresh_from_db()
    assert jr.status == "approved" and jr.decided_by == t["alice"]
    roles = dict(Membership.objects.filter(user=jr.user).values_list("company_id", "role"))
    assert roles == {t["acme_hold"].pk: "member", t["acme_ops"].pk: "member"}
    assert not AccountUser.objects.get(account=t["acme"], user=jr.user).is_admin
    assert mail.outbox[-1].to == ["mary@example.com"]
    assert "Acme Holding B.V." in mail.outbox[-1].body


def test_admin_may_grant_only_the_other_company(client, john_account):
    t = john_account
    jr = _request(t)
    client.force_login(t["alice"])
    client.post(
        f"/users/requests/{jr.pk}/",
        {"action": "approve", "companies": [str(t["acme_hold"].pk)], "role": "read_only"},
    )
    roles = dict(Membership.objects.filter(user=jr.user).values_list("company_id", "role"))
    assert roles == {t["acme_hold"].pk: "read_only"}


def test_approve_needs_a_company(client, john_account):
    t = john_account
    jr = _request(t)
    client.force_login(t["alice"])
    resp = client.post(f"/users/requests/{jr.pk}/", {"action": "approve", "role": "member"})
    assert "Pick at least one company" in resp.content.decode()
    jr.refresh_from_db()
    assert jr.status == "pending"


def test_admin_rejects(client, john_account):
    t = john_account
    jr = _request(t)
    client.force_login(t["alice"])
    client.post(f"/users/requests/{jr.pk}/", {"action": "reject"})
    jr.refresh_from_db()
    assert jr.status == "rejected"
    assert not AccountUser.objects.filter(user=jr.user).exists()
    assert "did not approve" in mail.outbox[-1].body
    client.force_login(jr.user)
    assert "was not approved" in client.get("/").content.decode()


def test_cannot_grant_a_company_of_another_customer(john_account):
    t = john_account
    jr = _request(t)
    with tenant_context(t["acme"].pk, t["alice"].pk), pytest.raises(services.DecisionError):
        services.approve(jr, t["alice"], [t["beta_co"].pk], "member")


def test_only_customer_admins_review_requests(client, john_account):
    t = john_account
    jr = _request(t)
    client.force_login(t["bob"])
    assert client.get(f"/users/requests/{jr.pk}/").status_code == 403
    client.force_login(t["carol"])  # admin of another customer
    assert client.get(f"/users/requests/{jr.pk}/").status_code in (403, 404)


def test_join_requests_are_isolated(john_account):
    t = john_account
    jr = _request(t)
    with tenant_context(t["beta"].pk, t["carol"].pk):
        assert not JoinRequest.objects.exists()
    with tenant_context(t["acme"].pk, t["alice"].pk):
        assert list(JoinRequest.objects.all()) == [jr]
    with tenant_context(None, jr.user_id):  # the person who asked sees their own
        assert list(JoinRequest.objects.all()) == [jr]


def test_over_plan_limit_warns_but_allows(client, john_account):
    from ledgerax.plans.models import Plan

    t = john_account
    Account.objects.filter(pk=t["acme"].pk).update(plan=Plan.objects.get(code="core"))
    jr = _request(t)
    client.force_login(t["alice"])
    assert "goes over the plan" in client.get(f"/users/requests/{jr.pk}/").content.decode()


def test_sign_up_closed_when_switched_off(client, db, settings):
    settings.LEDGERAX_SIGNUP_ENABLED = False
    assert client.get("/signup/").status_code == 404
    assert "/signup/" not in client.get("/login/").content.decode()


def test_honeypot_creates_nothing(client, db):
    client.post("/signup/", _form(company_name="Bot B.V.", website="http://spam"))
    assert not User.objects.filter(email="mary@example.com").exists()
