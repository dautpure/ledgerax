"""The process framework: catalogue rules, status from the calendar, page, panel and sidebar."""

import datetime as dt

import pytest
from django.urls import NoReverseMatch, reverse

from ledgerax.compliance.calendar import sync_calendar
from ledgerax.compliance.models import ComplianceProfile, ComplianceTask
from ledgerax.compliance.timeline import build_timeline
from ledgerax.modules.rules import MODULES, modules_for
from ledgerax.processes.catalogue import BY_CODE, BY_KIND, PROCESSES
from ledgerax.processes.registry import SECTION_TITLES, section_by_slug, section_slug
from ledgerax.processes.services import (
    DUE_WINDOW_DAYS,
    Board,
    ProcessRow,
    applicable,
    build_board,
    month_rows,
    parse_month,
    sidebar_summary,
)
from ledgerax.tenancy.models import Company

TODAY = dt.date(2026, 12, 5)


# --- Catalogue rules -------------------------------------------------------------


def test_codes_unique_and_sections_known():
    """Every process has a unique code and sits in a known section."""
    assert len(BY_CODE) == len(PROCESSES)
    for p in PROCESSES:
        assert p.section in SECTION_TITLES, p.code
        assert p.title and p.summary and p.frequency, p.code


def test_each_calendar_kind_belongs_to_one_process():
    """A deadline on the calendar maps to at most one process."""
    seen: dict[str, str] = {}
    for p in PROCESSES:
        for kind in p.kinds:
            assert kind in ComplianceTask.Kind.values, (p.code, kind)
            assert kind not in seen, f"{kind} in {seen.get(kind)} and {p.code}"
            seen[kind] = p.code
    assert seen == {k: p.code for k, p in BY_KIND.items()}


def test_url_names_modules_and_flags_exist():
    """Start buttons and step links resolve; modules and settings flags are real."""
    codes = {m.code for m in MODULES}
    fields = {f.name for f in ComplianceProfile._meta.get_fields()}
    for p in PROCESSES:
        if p.built:
            assert p.url_name and p.start_label, p.code
            reverse(p.url_name)
        for step in p.steps:
            if step.url_name:
                try:
                    reverse(step.url_name)
                except NoReverseMatch:  # pragma: no cover - the assert explains
                    pytest.fail(f"{p.code}: unknown step URL {step.url_name}")
        assert not p.module or p.module in codes, p.code
        assert not p.profile_flag or p.profile_flag in fields, p.code


def test_section_slugs_round_trip():
    """Sidebar ⓘ buttons use the slug; the panel finds the section again."""
    for title in SECTION_TITLES:
        assert section_by_slug(section_slug(title)) == title
    assert section_slug("Company & group") == "company-group"
    assert section_by_slug("nope") is None


def test_parse_month():
    assert parse_month("2027-01", TODAY) == dt.date(2027, 1, 1)
    assert parse_month("junk", TODAY) == dt.date(2026, 12, 1)
    assert parse_month(None, TODAY) == dt.date(2026, 12, 1)


# --- Which processes apply --------------------------------------------------------


@pytest.fixture
def ops(two_tenants):
    """Acme Ops B.V. (employees, VAT, sales), added 1 June 2026, calendar synced."""
    company = two_tenants["acme_ops"]
    Company.objects.filter(pk=company.pk).update(created_at=dt.datetime(2026, 6, 1, tzinfo=dt.UTC))
    company.refresh_from_db()
    sync_calendar(company, TODAY)
    return company


def test_applicability_follows_modules_form_and_settings(ops):
    """A BV gets Vpb but no owner's income tax; ICP needs the setting; payroll needs the role."""
    modules = modules_for(ops)
    codes = {p.code for p in applicable(ops, modules)}
    assert {"vat-return", "vpb-return", "dividend", "pay-run"} <= codes
    assert "income-tax" not in codes and "hours-criterion" not in codes
    assert "icp-listing" not in codes
    ComplianceProfile.objects.update_or_create(
        company=ops, defaults={"account": ops.account, "files_icp": True}
    )
    assert "icp-listing" in {p.code for p in applicable(ops, modules)}
    hidden = {p.code for p in applicable(ops, modules, sees_payroll=False)}
    assert "pay-run" not in hidden and "vat-return" in hidden


def test_eenmanszaak_gets_owner_processes(two_tenants):
    company = two_tenants["beta_co"]
    company.legal_form = Company.LegalForm.EENMANSZAAK
    company.save()
    codes = {p.code for p in applicable(company, modules_for(company))}
    assert {"income-tax", "hours-criterion", "move-to-bv"} <= codes
    assert "vpb-return" not in codes and "dividend" not in codes


# --- Status from the calendar -----------------------------------------------------


def _row(board: Board, code: str) -> ProcessRow:
    """A process's row, which must be on the board."""
    row = board.find(code)
    assert row is not None, code
    return row


def test_status_overdue_due_and_done(ops):
    """Q3 VAT is overdue on 5 Dec; once done, Q4 (31 Jan) is due within 6 weeks."""
    board = build_board(ops, modules_for(ops), TODAY)
    vat = _row(board, "vat-return")
    assert vat.state == "overdue" and vat.needs_action
    assert vat.label.startswith("Overdue")
    assert "action" in vat.filters
    q3 = ComplianceTask.objects.get(company=ops, key="vat-2026-Q3")
    q3.status, q3.done_on = ComplianceTask.Status.DONE, TODAY
    q3.save()
    later = dt.date(2026, 12, 21)
    vat = _row(build_board(ops, modules_for(ops), later), "vat-return")
    q4 = vat.next_task
    assert q4 is not None
    assert q4.due_date == dt.date(2027, 1, 31)
    assert (q4.due_date - later).days <= DUE_WINDOW_DAYS
    assert _row(build_board(ops, modules_for(ops), TODAY), "vat-return").state == "todo"
    assert vat.state == "due" and "due 31 Jan" in vat.label
    assert vat.done_this_year and "done" in vat.filters
    assert vat.start_url == q4.link


def test_status_done_and_ongoing(ops):
    """With nothing open the last ticked-off deadline shows; undated processes show their badge."""
    ComplianceTask.objects.filter(company=ops, kind="vat").update(
        status=ComplianceTask.Status.DONE, done_on=TODAY
    )
    board = build_board(ops, modules_for(ops), TODAY)
    vat = _row(board, "vat-return")
    assert vat.state == "done" and "done 5 Dec" in vat.label
    invoice = _row(board, "create-invoice")
    assert invoice.state == "ongoing" and invoice.label == "When you deliver"
    assert invoice.start_url == reverse("sales:invoices")


def test_coming_soon_and_counts(ops):
    board = build_board(ops, modules_for(ops), TODAY)
    peppol = _row(board, "e-invoicing")
    assert peppol.state == "coming_soon" and peppol.start_url == ""
    assert "soon" in peppol.filters
    assert board.coming_soon == sum(1 for r in board.rows if not r.process.built)
    assert board.needs_action == board.overdue + board.due >= 1
    assert [s.title for s in board.sections] == [
        t for t in SECTION_TITLES if any(r.process.section == t for r in board.rows)
    ]


def test_sidebar_summary_counts_due_per_section(ops):
    summary = sidebar_summary(ops, modules_for(ops), TODAY)
    board = build_board(ops, modules_for(ops), TODAY)
    for block in board.sections:
        assert summary[block.title].count == len(block.rows)
        assert summary[block.title].due == block.action_count
    assert summary["*"].due == board.needs_action


# --- Timeline -------------------------------------------------------------------


def test_month_rows_link_deadlines_to_processes(ops):
    """January lists the VAT return under its process; December keeps overdue items from earlier."""
    timeline = build_timeline(ops, TODAY)
    allowed = {p.code for p in applicable(ops, modules_for(ops))}
    january = month_rows(timeline, dt.date(2027, 1, 1), allowed)
    vat = next(r for r in january if r.process and r.process.code == "vat-return")
    assert vat.title == "File the VAT return" and vat.section == "Accounting"
    assert vat.state == "todo" and vat.label == "To do"
    december = month_rows(timeline, dt.date(2026, 12, 1), allowed)
    assert any(r.state == "overdue" and r.item.due_date < dt.date(2026, 12, 1) for r in december)


# --- Screens --------------------------------------------------------------------


def _as_alice_in_ops(client, two_tenants):
    client.force_login(two_tenants["alice"])
    session = client.session
    session["active_company_id"] = two_tenants["acme_ops"].pk
    session.save()


def test_processes_page(client, two_tenants):
    _as_alice_in_ops(client, two_tenants)
    html = client.get(reverse("processes:index")).content.decode()
    for text in ("Needs action", "All processes", "Done this year", "Coming soon"):
        assert text in html
    assert "Process timeline" in html
    assert "File the VAT return" in html
    assert 'id="section-accounting"' in html
    assert 'data-proc-tab="action"' in html


def test_processes_page_tab_from_query(client, two_tenants):
    _as_alice_in_ops(client, two_tenants)
    html = client.get(reverse("processes:index") + "?show=soon").content.decode()
    assert 'data-show="soon"' in html
    html = client.get(reverse("processes:index") + "?show=junk").content.decode()
    assert 'data-show="all"' in html


def test_detail_panel_htmx_and_full_page(client, two_tenants):
    _as_alice_in_ops(client, two_tenants)
    url = reverse("processes:detail", args=["vat-return"])
    panel = client.get(url, HTTP_HX_REQUEST="true").content.decode()
    assert "Aangifte omzetbelasting" in panel
    assert "Steps in Ledgerax" in panel
    assert "<html" not in panel
    page = client.get(url).content.decode()
    assert 'id="process-detail"' in page and "Process timeline" in page
    assert client.get(reverse("processes:detail", args=["income-tax"])).status_code == 404
    soon = client.get(reverse("processes:detail", args=["e-invoicing"]), HTTP_HX_REQUEST="true")
    assert "Ask for it" in soon.content.decode()


def test_timeline_card_htmx(client, two_tenants):
    _as_alice_in_ops(client, two_tenants)
    url = reverse("processes:timeline") + "?month=2027-01"
    card = client.get(url, HTTP_HX_REQUEST="true").content.decode()
    assert "January 2027" in card and "File the VAT return" in card
    assert client.get(url).status_code == 302


def test_section_panel_and_sidebar(client, two_tenants):
    _as_alice_in_ops(client, two_tenants)
    panel = client.get(
        reverse("processes:section", args=["accounting"]), HTTP_HX_REQUEST="true"
    ).content.decode()
    assert "Processes in Accounting" in panel and "File the VAT return" in panel
    assert client.get(reverse("processes:section", args=["nope"])).status_code == 404
    html = client.get(reverse("web:dashboard")).content.decode()
    assert reverse("processes:section", args=["accounting"]) in html
    assert reverse("processes:index") in html
    assert " due</a>" in html


def test_member_without_payroll_role_sees_no_payroll_processes(client, two_tenants):
    client.force_login(two_tenants["bob"])
    html = client.get(reverse("processes:index")).content.decode()
    assert "Run payroll and send payslips" not in html
    assert (
        client.get(
            reverse("processes:detail", args=["pay-run"]), HTTP_HX_REQUEST="true"
        ).status_code
        == 404
    )
