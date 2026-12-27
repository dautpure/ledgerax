"""Demo-data generate/delete: flagged rows only, never in production."""

import datetime as dt
import threading

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from ledgerax.core import audit
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import bypass_rls
from ledgerax.demo import jobs
from ledgerax.demo.services import DemoToolsDisabledError, demo_counts, purge_demo, seed_demo
from ledgerax.tenancy.models import Account, Company
from ledgerax.users.models import User


def test_seed_creates_flagged_data():
    summary = seed_demo(2)
    assert summary.accounts == 2
    assert Account.objects.filter(is_demo=True).count() == 2
    assert Company.objects.filter(account__is_demo=True).count() == summary.companies
    assert User.objects.filter(is_demo=True).count() == 12
    assert demo_counts() == summary


def test_purge_deletes_only_demo_data(two_tenants):
    admin = User.objects.create_superuser("admin@example.com", "x" * 14)
    seed_demo(2)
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
    assert client.get("/platform/demo/").status_code == 200
    resp = client.post("/platform/demo/generate/", {"accounts": "1"}, follow=True)
    assert "Generated demo data: 1 accounts" in resp.content.decode()
    assert Account.objects.filter(is_demo=True).count() == 1
    resp = client.post("/platform/demo/delete/", follow=True)
    assert "Deleted demo data: 1 accounts" in resp.content.decode()
    assert Account.objects.filter(is_demo=True).count() == 0


def test_admin_buttons_need_staff(client, two_tenants):
    client.force_login(two_tenants["alice"])
    resp = client.post("/platform/demo/generate/", {"accounts": "1"})
    assert resp.status_code == 302 and "/platform/login/" in resp["Location"]
    assert not Account.objects.filter(is_demo=True).exists()


def test_admin_page_404_when_disabled(client, settings):
    settings.LEDGERAX_DEMO_TOOLS_ENABLED = False
    client.force_login(User.objects.create_superuser("admin@example.com", "x" * 14))
    assert client.get("/platform/demo/").status_code == 404
    assert client.post("/platform/demo/delete/").status_code == 404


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
    from ledgerax.assettax.models import PropertyAssessment, Vehicle

    assert PropertyAssessment.objects.filter(bill__isnull=False).exists()
    assert Vehicle.objects.filter(holding="operational_lease").exists()
    from ledgerax.mileage.models import Car, MileageClaim, Trip
    from ledgerax.mileage.services import car_log

    business_car = Car.objects.get(ownership="business")
    assert Trip.objects.filter(car=business_car).exists()
    assert not car_log(business_car, business_car.used_from.year).gaps
    purge_demo()
    assert not Trip.objects.exists() and not MileageClaim.objects.exists()
    assert not JournalEntry.objects.exists() and not JournalLine.objects.exists()
    assert not PropertyAssessment.objects.exists() and not Vehicle.objects.exists()
    assert demo_counts().invoices == 0


def test_admin_generate_refuses_bad_counts(client):
    admin = User.objects.create_superuser("admin@example.com", "x" * 14)
    client.force_login(admin)
    for value in ("0", "51", "x"):
        resp = client.post("/platform/demo/generate/", {"accounts": value}, follow=True)
        assert "from 1 to 50" in resp.content.decode()
    assert not Account.objects.filter(is_demo=True).exists()


def test_job_failure_is_shown_on_the_tools_page(client):
    admin = User.objects.create_superuser("admin@example.com", "x" * 14)
    client.force_login(admin)

    def boom():
        raise RuntimeError("database went away")

    jobs.start("Generate 3 demo accounts", boom)
    job = jobs.last_job()
    assert job is not None and job.failed and not job.running
    assert "database went away" in job.summary
    page = client.get("/platform/demo/").content.decode()
    assert "Last run did not finish" in page and "database went away" in page
    # The lock was released: the next job can start.
    jobs.start("Delete all demo data", purge_demo)
    last = jobs.last_job()
    assert last is not None and last.action == "demo.purge"


def test_running_job_blocks_a_second_one_and_refreshes_the_page(client):
    admin = User.objects.create_superuser("admin@example.com", "x" * 14)
    client.force_login(admin)
    assert jobs._lock.acquire(blocking=False)
    try:
        resp = client.post("/platform/demo/generate/", {"accounts": "1"}, follow=True)
        assert "still being changed" in resp.content.decode()
    finally:
        jobs._lock.release()
    audit.record("demo.started", summary="Generate 1 demo account")
    page = client.get("/platform/demo/").content.decode()
    assert "Working on it" in page and 'http-equiv="refresh"' in page


def test_cut_off_job_stops_blocking_after_a_while():
    audit.record("demo.started", summary="Generate 3 demo accounts")
    with bypass_rls():
        AuditEvent.objects.filter(action="demo.started").update(
            created_at=timezone.now() - jobs.STALE_AFTER - dt.timedelta(minutes=1)
        )
    job = jobs.last_job()
    assert job is not None and not job.running and job.failed


@pytest.mark.django_db(transaction=True)
def test_background_thread_generates(settings):
    settings.LEDGERAX_DEMO_IN_BACKGROUND = True
    jobs.start("Generate 1 demo account", lambda: seed_demo(1))
    for thread in threading.enumerate():
        if thread.name == "ledgerax-demo":
            thread.join(timeout=120)
    job = jobs.last_job()
    assert job is not None and job.action == "demo.seed", job
    assert Account.objects.filter(is_demo=True).count() == 1
    purge_demo()
