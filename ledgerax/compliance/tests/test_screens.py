"""Phase 4 screens render and their buttons work: calendar, year-end, Vpb, dividends."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.books.chart import system_account
from ledgerax.books.models import FiscalYear, LedgerAccount
from ledgerax.books.posting import Line, post_entry
from ledgerax.compliance.models import ComplianceProfile, ComplianceTask
from ledgerax.corporate.models import Dividend, FiscalUnity, Shareholder, VpbEstimate
from ledgerax.readiness.services import check_year

D = Decimal


def _login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops, customer admin) with a 2025 profit of 5000."""
    company = books["company"]
    post_entry(
        company,
        dt.date(2025, 5, 1),
        "Sale",
        [
            Line(account=system_account(company, "bank"), debit=D(5000)),
            Line(account=LedgerAccount.objects.get(company=company, code="8020"), credit=D(5000)),
        ],
    )
    return _login(client, books["alice"], company)


def test_every_phase4_screen_renders(owner, books):
    company = books["company"]
    Shareholder.objects.create(account=company.account, company=company, name="X", percentage=100)
    d = Dividend.objects.create(
        account=company.account,
        company=company,
        number="DIV2026-01",
        fiscal_year=2025,
        decision_date=dt.date(2026, 6, 1),
        payable_date=dt.date(2026, 6, 1),
        gross_amount=D(100),
    )
    urls = [
        reverse("compliance:calendar"),
        reverse("compliance:calendar") + "?scope=all&show=all",
        reverse("compliance:calendar") + "?show=done",
        reverse("compliance:settings"),
        reverse("books:years"),
        reverse("books:year", args=[2025]),
        reverse("books:annual_accounts", args=[2025]),
        reverse("books:annual_accounts", args=[2025]) + "?print=1",
        reverse("corporate:vpb"),
        reverse("corporate:vpb_year", args=[2025]),
        reverse("corporate:vpb_unity"),
        reverse("corporate:dividends"),
        reverse("corporate:dividend_create"),
        reverse("corporate:dividend", args=[d.pk]),
        reverse("corporate:dividend_edit", args=[d.pk]),
        reverse("corporate:resolution", args=[d.pk]),
        reverse("corporate:shareholder_create"),
    ]
    for url in urls:
        assert owner.get(url).status_code == 200, url
    assert ComplianceProfile.objects.filter(company=company).exists()


def test_calendar_buttons(owner, books):
    company = books["company"]
    owner.get(reverse("compliance:calendar"))
    r = owner.post(
        reverse("compliance:task_create"),
        {"title": "Final return eenmanszaak 2025", "due_date": "2026-12-20"},
    )
    assert r.status_code == 302
    task = ComplianceTask.objects.get(company=company, title__startswith="Final return")
    owner.post(reverse("compliance:task_status", args=[task.pk]), {"status": "done", "note": "ok"})
    task.refresh_from_db()
    assert task.status == "done" and task.done_by == books["alice"] and task.note == "ok"
    owner.post(reverse("compliance:task_status", args=[task.pk]), {"status": "open"})
    task.refresh_from_db()
    assert task.is_open and task.done_on is None
    generated = ComplianceTask.objects.exclude(key="").filter(company=company).first()
    assert generated is not None
    owner.post(reverse("compliance:task_delete", args=[generated.pk]))
    assert ComplianceTask.objects.filter(pk=generated.pk).exists()
    owner.post(reverse("compliance:task_delete", args=[task.pk]))
    assert not ComplianceTask.objects.filter(pk=task.pk).exists()
    r = owner.post(
        reverse("compliance:settings"),
        {"files_icp": "on", "reminder_days": "30, x, 7", "insurance_name": ""},
    )
    assert r.status_code == 302
    profile = ComplianceProfile.objects.get(company=company)
    assert profile.files_icp and profile.reminder_days == "30,7" and not profile.runs_payroll
    assert ComplianceTask.objects.filter(company=company, kind="icp").exists()


def test_year_vpb_and_dividend_flow_through_the_web(owner, books):
    company = books["company"]
    owner.post(
        reverse("corporate:vpb_year", args=[2025]),
        {
            "non_deductible": "100",
            "other_adjustments": "0",
            "loss_offset": "0",
            "provisional_paid": "0",
        },
    )
    est = VpbEstimate.objects.get(company=company, year=2025)
    assert est.non_deductible == 100
    owner.post(reverse("corporate:vpb_book", args=[2025]))
    est.refresh_from_db()
    assert est.booked_tax == D("969.00")  # 19% of 5100
    owner.post(reverse("corporate:vpb_undo", args=[2025]))
    est.refresh_from_db()
    assert est.provision_entry is None
    owner.post(reverse("corporate:vpb_book", args=[2025]))
    fy = FiscalYear.objects.get(company=company, year=2025)
    owner.post(
        reverse("books:year_close", args=[2025]),
        {"accept": "1", "seen": check_year(fy).fingerprint},  # no statement was uploaded
    )
    fy = FiscalYear.objects.get(company=company, year=2025)
    assert fy.is_closed
    owner.post(
        reverse("books:year", args=[2025]),
        {"adopted_on": "2026-05-10", "kvk_filed_on": "2026-05-12"},
    )
    fy.refresh_from_db()
    assert fy.adopted_on == dt.date(2026, 5, 10)
    owner.post(reverse("books:year_reopen", args=[2025]))
    fy.refresh_from_db()
    assert fy.is_closed  # adopted: refused

    owner.post(
        reverse("corporate:shareholder_create"),
        {"name": "DGA", "percentage": "100", "is_director": "on"},
    )
    r = owner.post(
        reverse("corporate:dividend_create"),
        {
            "fiscal_year": "2025",
            "gross_amount": "1000",
            "decision_date": "2026-06-01",
            "payable_date": "2026-06-10",
            "liquidity_confirmed": "on",
        },
    )
    d = Dividend.objects.get(company=company)
    assert r.url == reverse("corporate:dividend", args=[d.pk])
    owner.post(reverse("corporate:dividend_book", args=[d.pk]))
    d.refresh_from_db()
    assert d.is_booked and d.shares.get().tax == D(150)
    assert ComplianceTask.objects.filter(company=company, key=f"divtax-{d.number}").count() == 0
    owner.get(reverse("compliance:calendar"))
    assert ComplianceTask.objects.get(company=company, key=f"divtax-{d.number}").due_date == (
        dt.date(2026, 7, 10)
    )
    owner.post(reverse("corporate:dividend_undo", args=[d.pk]))
    d.refresh_from_db()
    assert not d.is_booked


def test_members_and_read_only_users_cannot_close(client, books):
    company = books["company"]
    member = _login(client, books["bob"], company)
    assert member.get(reverse("books:year", args=[2025])).status_code == 200
    assert member.post(reverse("books:year_close", args=[2025])).status_code == 403
    assert member.post(reverse("corporate:vpb_book", args=[2025])).status_code == 403


def test_fiscal_unity_setup_by_admin(client, books):
    hold, ops = books["acme_hold"], books["acme_ops"]
    c = _login(client, books["alice"], hold)
    r = c.post(reverse("corporate:vpb_unity"), {"start_year": "2026", "members": [ops.pk]})
    assert r.status_code == 302
    unity = FiscalUnity.objects.get(parent=hold)
    assert [m.company for m in unity.members.all()] == [ops]
    c.post(reverse("corporate:vpb_unity"), {"delete": "1", "start_year": "2026"})
    assert not FiscalUnity.objects.exists()
