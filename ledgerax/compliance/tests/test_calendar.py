"""Compliance calendar: generated deadlines, ticking off, settings and reminders."""

import datetime as dt

import pytest
from django.core import mail

from ledgerax.books.models import VatPeriod
from ledgerax.books.year_end import close_year, fiscal_year, record_filing
from ledgerax.compliance.calendar import profile_for, sync_calendar, wanted_tasks
from ledgerax.compliance.models import ComplianceTask
from ledgerax.compliance.reminders import OVERDUE, due_marker, send_reminders
from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.models import Company

TODAY = dt.date(2026, 12, 5)


@pytest.fixture(autouse=True)
def _companies_added_long_ago(two_tenants):
    """Pretend every company was added to Ledgerax a year ago."""
    Company.objects.update(created_at=dt.datetime(2025, 12, 1, tzinfo=dt.UTC))
    for key in ("acme_hold", "acme_ops", "beta_co"):
        two_tenants[key].refresh_from_db()


def _keys(company, today=TODAY):
    return {w.key: w for w in wanted_tasks(company, today)}


def test_deadlines_before_the_company_joined_are_left_out(books):
    company = books["company"]
    company.created_at = dt.datetime(2026, 11, 15, tzinfo=dt.UTC)
    keys = _keys(company)
    assert "vat-2026-Q3" not in keys and "vat-2026-Q4" in keys


def test_operating_bv_gets_the_standard_deadlines(books):
    company = books["company"]
    keys = _keys(company)
    assert keys["vat-2026-Q4"].due_date == dt.date(2027, 1, 31)
    assert keys["vat-2026-Q3"].due_date == dt.date(2026, 10, 31)
    assert "vat-2026-Q2" not in keys  # more than 90 days ago
    assert keys["accounts-2026"].due_date == dt.date(2027, 5, 31)
    assert keys["close-2026"].due_date == dt.date(2027, 4, 30)
    assert keys["kvk-2025"].due_date == dt.date(2026, 12, 31)  # 12 months, not adopted
    assert "kvk-2026" not in keys  # further than a year ahead
    assert keys["vpb-2026"].due_date == dt.date(2027, 6, 1)
    assert keys["ubo-2027"].due_date == dt.date(2027, 3, 31)
    # An operating BV in a group: payroll, DBA check and management fee review by default.
    assert keys["payroll-2026-11"].due_date == dt.date(2026, 12, 31)
    assert keys["jaaropgave-2026"].due_date == dt.date(2027, 1, 31)
    assert "dba-2027" in keys and "mgmt-fee-2027" in keys
    assert "icp-2026-Q4" not in keys and "vpb-term-2027-01" not in keys


def test_settings_switch_deadlines_on_and_off(books):
    company = books["company"]
    profile = profile_for(company)
    profile.runs_payroll = False
    profile.files_icp = True
    profile.provisional_vpb = True
    profile.dga_income_tax = True
    profile.insurance_expires_on = dt.date(2027, 3, 1)
    profile.save()
    keys = _keys(company)
    assert not any(k.startswith("payroll-") for k in keys)
    assert "icp-2026-Q4" in keys and "vpb-term-2027-01" in keys
    assert keys["income-tax-2026"].due_date == dt.date(2027, 5, 1)
    assert keys["insurance-20270301"].kind == ComplianceTask.Kind.INSURANCE


def test_holding_and_eenmanszaak(two_tenants):
    hold = two_tenants["acme_hold"]
    hold.legal_form = Company.LegalForm.HOLDING_BV
    keys = _keys(hold)
    assert not any(k.startswith("payroll-") for k in keys)
    assert "mgmt-fee-2027" in keys  # it has a subsidiary
    sole = two_tenants["beta_co"]
    sole.legal_form = Company.LegalForm.EENMANSZAAK
    keys = _keys(sole)
    assert "accounts-2026" not in keys and "ubo-2027" not in keys
    assert "income-tax-2026" in keys and "vat-2026-Q4" in keys


def test_sync_adds_updates_ticks_off_and_removes(books):
    company = books["company"]
    created = sync_calendar(company, TODAY)
    assert created == ComplianceTask.objects.filter(company=company).count() > 10
    assert sync_calendar(company, TODAY) == 0  # idempotent
    VatPeriod.objects.create(
        account=company.account,
        company=company,
        year=2026,
        quarter=3,
        status=VatPeriod.Status.FILED,
    )
    sync_calendar(company, TODAY)
    task = ComplianceTask.objects.get(company=company, key="vat-2026-Q3")
    assert task.status == "done" and task.done_by is None
    profile = profile_for(company)
    profile.runs_payroll = False
    profile.save()
    done_payroll = ComplianceTask.objects.get(company=company, key="payroll-2026-10")
    done_payroll.status = "done"
    done_payroll.save()
    sync_calendar(company, TODAY)
    assert not ComplianceTask.objects.filter(company=company, key="payroll-2026-11").exists()
    assert ComplianceTask.objects.filter(pk=done_payroll.pk).exists()  # done ones stay


def test_year_tasks_follow_the_year_end(books):
    company = books["company"]
    today = dt.date(2026, 3, 1)
    fy = fiscal_year(company, 2025)
    sync_calendar(company, today)
    close_year(fy)
    record_filing(fy, adopted_on=dt.date(2026, 2, 20), kvk_filed_on=None)
    sync_calendar(company, today)
    tasks = {t.key: t for t in ComplianceTask.objects.filter(company=company)}
    assert tasks["close-2025"].status == "done"
    assert tasks["accounts-2025"].status == "done"
    assert tasks["accounts-2025"].done_on == dt.date(2026, 2, 20)
    assert tasks["kvk-2025"].due_date == dt.date(2026, 2, 28)  # 8 days after adoption
    assert tasks["kvk-2025"].is_open


def test_reminders_once_per_offset_and_overdue(books):
    company = books["company"]
    task = ComplianceTask.objects.create(
        account=company.account, company=company, title="Own", due_date=TODAY
    )
    offsets = [14, 3]
    assert due_marker(task, offsets, TODAY - dt.timedelta(days=20)) is None
    assert due_marker(task, offsets, TODAY - dt.timedelta(days=10)) == 14
    task.reminders_sent = [14]
    assert due_marker(task, offsets, TODAY - dt.timedelta(days=10)) is None
    assert due_marker(task, offsets, TODAY - dt.timedelta(days=2)) == 3
    task.reminders_sent = [14, 3]
    assert due_marker(task, offsets, TODAY + dt.timedelta(days=1)) == OVERDUE
    assert due_marker(task, offsets, TODAY + dt.timedelta(days=30)) is None  # too old


def test_send_reminders_mails_owners_and_admins_once(books):
    company = books["company"]
    for c in Company.objects.all():
        profile_for(c)
    ComplianceTask.objects.create(
        account=company.account,
        company=company,
        title="Sign the insurance renewal",
        due_date=dt.date.today() + dt.timedelta(days=2),
    )
    sent = send_reminders()
    assert sent >= 1
    to = {m.to[0] for m in mail.outbox}
    assert "alice@example.com" in to  # owner and admin
    assert "bob@example.com" not in to  # member
    body = next(m.body for m in mail.outbox if m.to == ["alice@example.com"])
    assert "Sign the insurance renewal" in body
    mail.outbox.clear()
    send_reminders()
    assert not any("Sign the insurance renewal" in m.body for m in mail.outbox)


def test_demo_accounts_get_no_reminders(books):
    acme = books["acme"]
    acme.is_demo = True
    acme.save()
    beta = books["beta"]
    beta.is_demo = True
    beta.save()
    ComplianceTask.objects.create(
        account=acme,
        company=books["company"],
        title="Demo",
        due_date=dt.date.today(),
    )
    assert send_reminders() == 0


def test_compliance_rows_are_isolated(books):
    sync_calendar(books["company"], TODAY)
    with tenant_context(books["beta"].pk):
        assert not ComplianceTask.objects.exists()
    with tenant_context(books["acme"].pk):
        assert ComplianceTask.objects.exists()


@pytest.mark.parametrize("days", ["14,3", "30, 7 ,1"])
def test_reminder_offsets_parse(books, days):
    profile = profile_for(books["company"])
    profile.reminder_days = days
    assert profile.reminder_offsets == sorted({int(d) for d in days.split(",")}, reverse=True)
