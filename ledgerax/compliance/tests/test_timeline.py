"""Dashboard obligations timeline: months, statuses, range and the HTMX card."""

import datetime as dt

import pytest

from ledgerax.books.models import VatPeriod
from ledgerax.compliance.calendar import projected_tasks, sync_calendar
from ledgerax.compliance.models import ComplianceTask
from ledgerax.compliance.timeline import MAX_AHEAD, MAX_BACK, build_timeline, clamp_range
from ledgerax.tenancy.models import Company

TODAY = dt.date(2026, 12, 5)


@pytest.fixture
def ops(two_tenants):
    """Acme Ops, added to Ledgerax on 1 June 2026, with its calendar synced."""
    company = two_tenants["acme_ops"]
    Company.objects.filter(pk=company.pk).update(created_at=dt.datetime(2026, 6, 1, tzinfo=dt.UTC))
    company.refresh_from_db()
    sync_calendar(company, TODAY)
    return company


def _month(timeline, year, month):
    years = {y.year: y for y in timeline.years}
    return years[year].months[month - 1]


def test_default_range_is_last_this_and_next_year(ops):
    tl = build_timeline(ops, TODAY)
    assert [y.year for y in tl.years] == [2025, 2026, 2027]
    assert all(len(y.months) == 12 for y in tl.years)
    assert _month(tl, 2026, 12).is_current
    assert tl.is_default and tl.can_go_back and tl.can_go_ahead


def test_statuses_follow_the_calendar(ops):
    task = ComplianceTask.objects.get(company=ops, key="vat-2026-Q3")
    assert task.due_date == dt.date(2026, 10, 31)
    tl = build_timeline(ops, TODAY)
    october = _month(tl, 2026, 10)
    assert october.state == "overdue"
    task.status, task.done_on = ComplianceTask.Status.DONE, TODAY
    task.save()
    october = _month(build_timeline(ops, TODAY), 2026, 10)
    vat = next(i for i in october.items if "VAT return Q3 2026" in i.title)
    assert vat.status == "done"
    january = _month(tl, 2027, 1)
    assert january.state == "open"


def test_far_future_deadlines_are_planned(ops):
    tl = build_timeline(ops, TODAY, back=0, ahead=3)
    assert [y.year for y in tl.years] == [2026, 2027, 2028, 2029]
    july_2029 = _month(tl, 2029, 7)
    assert july_2029.items and {i.status for i in july_2029.items} == {"planned"}
    assert not ComplianceTask.objects.filter(company=ops, due_date__year=2029).exists()


def test_past_before_ledgerax_shows_only_what_is_known_done(ops):
    VatPeriod.objects.create(
        account_id=ops.account_id,
        company=ops,
        year=2024,
        quarter=2,
        status=VatPeriod.Status.FILED,
    )
    tl = build_timeline(ops, TODAY, back=3)
    assert not _month(tl, 2025, 4).tracked
    assert _month(tl, 2025, 4).items == []  # Q1 2025 VAT: Ledgerax can't tell
    july = _month(tl, 2024, 7)
    assert [i.status for i in july.items if "VAT" in i.title] == ["done"]
    assert _month(tl, 2026, 6).tracked


def test_projected_tasks_cover_any_range(ops):
    keys = {w.key for w in projected_tasks(ops, dt.date(2020, 1, 1), dt.date(2020, 12, 31))}
    assert "vat-2020-Q1" in keys and "vat-2019-Q4" in keys and "vat-2020-Q4" not in keys


@pytest.mark.parametrize(
    ("back", "ahead", "expected"),
    [
        (None, None, (1, 1)),
        ("3", "2", (3, 2)),
        ("99", "99", (MAX_BACK, MAX_AHEAD)),
        ("-4", "x", (0, 1)),
    ],
)
def test_clamp_range(back, ahead, expected):
    assert clamp_range(back, ahead) == expected


def _login(client, two_tenants):
    client.force_login(two_tenants["alice"])
    session = client.session
    session["active_company_id"] = two_tenants["acme_ops"].pk
    session.save()


def test_dashboard_draws_the_timeline(client, two_tenants):
    _login(client, two_tenants)
    html = client.get("/?back=2&ahead=3").content.decode()
    today = dt.date.today()
    assert f"Jan {today.year - 2} \u2013 Dec {today.year + 3}" in html
    assert "Today ·" in html
    assert "data-tl-month" in html and "js/obligations.js" in html
    assert "Later" not in html.split("data-tl-scroll")[0]  # 3 ahead is the maximum


def test_range_buttons_swap_only_the_card(client, two_tenants):
    _login(client, two_tenants)
    response = client.get("/obligations/?back=4", headers={"HX-Request": "true"})
    html = response.content.decode()
    assert response.status_code == 200
    assert html.lstrip().startswith('<section id="obligations"')
    assert "Reset" in html
    plain = client.get("/obligations/?back=4")
    assert plain.status_code == 302 and plain["Location"].startswith("/?back=4")


def test_demo_history_is_ticked_off(ops, two_tenants):
    from ledgerax.demo.compliance_demo import seed_handled_history

    created = seed_handled_history([ops], two_tenants["alice"], TODAY)
    assert created > 0
    past = ComplianceTask.objects.filter(company=ops, due_date__lt=TODAY)
    assert past.exists() and not past.filter(status=ComplianceTask.Status.OPEN).exists()
    assert _month(build_timeline(ops, TODAY), 2026, 3).state == "done"


def test_bar_positions(ops):
    tl = build_timeline(ops, TODAY)
    assert tl.month_count == 36
    assert tl.position(dt.date(2025, 1, 1)) == 0
    assert tl.position(dt.date(2026, 1, 1)) == pytest.approx(100 / 3, abs=0.01)
    assert tl.position(dt.date(2030, 1, 1)) == 100
    assert 63 < tl.today_pct < 66
    assert tl.tracked_pct == pytest.approx(tl.position(dt.date(2026, 6, 1)))
