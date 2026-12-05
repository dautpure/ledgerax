"""Demo-data generate/delete: flagged rows only, never in production."""

import pytest
from django.core.management import CommandError, call_command

from ledgerax.demo.services import DemoToolsDisabledError, demo_counts, purge_demo, seed_demo
from ledgerax.tenancy.models import Account, Company
from ledgerax.users.models import User


def test_seed_creates_flagged_data():
    summary = seed_demo(2)
    assert summary.accounts == 2
    assert Account.objects.filter(is_demo=True).count() == 2
    assert Company.objects.filter(account__is_demo=True).count() == summary.companies
    assert User.objects.filter(is_demo=True).count() == 8
    assert demo_counts() == summary


def test_purge_deletes_only_demo_data(two_tenants):
    admin = User.objects.create_superuser("admin@example.com", "x" * 14)
    seed_demo(2, admin_user=admin)
    purge_demo()
    assert not Account.objects.filter(is_demo=True).exists()
    assert not User.objects.filter(is_demo=True).exists()
    assert set(Account.objects.values_list("name", flat=True)) == {"Acme", "Beta"}
    assert User.objects.filter(pk=admin.pk).exists()
    assert Company.objects.count() == 3


def test_disabled_tools_refuse(settings):
    settings.LEDGERAX_DEMO_TOOLS_ENABLED = False
    with pytest.raises(DemoToolsDisabledError):
        seed_demo(1)
    with pytest.raises(DemoToolsDisabledError):
        purge_demo()
    with pytest.raises(CommandError):
        call_command("seed_demo", "--accounts", "1")


def test_prod_env_refuses_even_if_flag_set(settings):
    settings.LEDGERAX_ENV = "prod"
    settings.LEDGERAX_DEMO_TOOLS_ENABLED = True
    with pytest.raises(DemoToolsDisabledError):
        seed_demo(1)


def test_prod_settings_hard_disable():
    import importlib

    import config.settings.prod as prod

    importlib.reload(prod)
    assert prod.LEDGERAX_DEMO_TOOLS_ENABLED is False


def test_commands(capsys):
    call_command("seed_demo", "--accounts", "1")
    assert Account.objects.filter(is_demo=True).count() == 1
    call_command("purge_demo")
    assert Account.objects.filter(is_demo=True).count() == 0


def test_admin_buttons(client):
    admin = User.objects.create_superuser("admin@example.com", "x" * 14)
    client.force_login(admin)
    assert client.get("/admin/demo/").status_code == 200
    resp = client.post("/admin/demo/generate/", {"accounts": "1", "add_me": "1"}, follow=True)
    assert "Generated 1 accounts" in resp.content.decode()
    assert Account.objects.filter(is_demo=True).count() == 1
    resp = client.post("/admin/demo/delete/", follow=True)
    assert "Deleted 1 accounts" in resp.content.decode()
    assert Account.objects.filter(is_demo=True).count() == 0


def test_admin_buttons_need_staff(client, two_tenants):
    client.force_login(two_tenants["alice"])
    resp = client.post("/admin/demo/generate/", {"accounts": "1"})
    assert resp.status_code == 302 and "/admin/login/" in resp["Location"]
    assert not Account.objects.filter(is_demo=True).exists()


def test_admin_page_404_when_disabled(client, settings):
    settings.LEDGERAX_DEMO_TOOLS_ENABLED = False
    client.force_login(User.objects.create_superuser("admin@example.com", "x" * 14))
    assert client.get("/admin/demo/").status_code == 404
    assert client.post("/admin/demo/delete/").status_code == 404


def test_demo_user_can_open_demo_account(client):
    seed_demo(1)
    owner = Account.objects.get(is_demo=True)
    user = User.objects.filter(
        is_demo=True, account_links__account=owner, account_links__is_admin=True
    ).get()
    assert client.login(username=user.email, password="ledgerax-demo")
    html = client.get("/").content.decode()
    assert "Holding B.V." in html


def test_seed_covers_the_books_and_purge_removes_them():
    from ledgerax.books.models import JournalEntry, JournalLine
    from ledgerax.books.reports import trial_balance
    from ledgerax.sales.models import Invoice

    summary = seed_demo(1)
    assert summary.invoices and summary.bills and summary.expenses and summary.time_entries
    for company in Company.objects.filter(account__is_demo=True, legal_form=Company.LegalForm.BV):
        rows = trial_balance(company)
        assert sum(r.debit for r in rows) == sum(r.credit for r in rows) > 0
    assert Invoice.objects.filter(kind="credit_note").exists()
    assert Invoice.objects.filter(status="draft").exists()
    purge_demo()
    assert not JournalEntry.objects.exists() and not JournalLine.objects.exists()
    assert demo_counts().invoices == 0
