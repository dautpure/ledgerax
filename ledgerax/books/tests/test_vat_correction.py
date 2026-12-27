"""Suppletie helper: the EUR 1,000 limit, box differences, routes, filing, screens, isolation."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from ledgerax.books import vat_correction as vc
from ledgerax.books.models import VatCorrection, VatCorrectionEntry, VatPeriod
from ledgerax.books.posting import PostingError, period_for
from ledgerax.books.reports import balance
from ledgerax.books.vat_correction_export import case_csv, case_pdf, copy_text
from ledgerax.books.vat_return import (
    build_return,
    check_can_finalise,
    finalise_period,
    form_figures,
    mark_filed,
)
from ledgerax.books.year_end import fiscal_years, open_vat_quarters
from ledgerax.core.csv_export import csv_bytes
from ledgerax.core.rls import tenant_context
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.tenancy.models import Membership

D = Decimal
Q1, Q2, Q3 = dt.date(2025, 2, 10), dt.date(2025, 5, 10), dt.date(2025, 8, 10)
R = VatCorrection.Route


def _sale(company, contact, price, date=Q1, code="S21"):
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=contact, issue_date=date
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Work", quantity=D(1), unit_price=D(price), vat_code=code
    )
    return finalise(inv)


def _file(company, day):
    return mark_filed(finalise_period(period_for(company, day)))


@pytest.fixture
def filed(books):
    """Acme Ops with Q1 2025 filed: EUR 10,000 turnover and EUR 2,100 VAT."""
    _sale(books["company"], books["customer"], "10000.00")
    return {**books, "q1": _file(books["company"], Q1)}


def _case(period):
    case = vc.open_case(period)
    assert case is not None
    return case


def _box(case, box):
    return next(r for r in case.rows if r.box == box)


# --- The limit ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("amounts", "expected"),
    [
        ([], False),
        (["999.99"], False),
        (["1000.00"], False),
        (["1000.01"], True),
        (["-1000.00"], False),
        (["-1000.01"], True),
        (["600.00", "600.00"], True),  # together above the limit
        (["600.00", "-600.00"], False),
        (["1500.00", "-1400.00"], True),  # one quarter above it, though the total is not
    ],
)
def test_limit(amounts, expected):
    assert vc.needs_suppletie(D(a) for a in amounts) is expected


def test_exactly_1000_vat_may_go_in_the_next_return(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "4761.90")  # 21% = 1,000.00 (rounded)
    case = _case(filed["q1"])
    assert case.net == D("1000.00") and not case.required and not case.needs_action
    _sale(company, filed["customer"], "0.05")  # one more cent of VAT
    case = _case(filed["q1"])
    assert case.net == D("1000.01") and case.required and case.needs_action


def test_corrections_of_one_quarter_are_netted(filed):
    inv = _sale(filed["company"], filed["customer"], "9000.00")
    assert _case(filed["q1"]).required
    note = create_credit_note(inv)
    note.issue_date = Q1
    note.save()
    finalise(note)
    case = _case(filed["q1"])
    assert case.net == 0 and len(case.entries) == 2 and not case.required
    assert case.changed_boxes == []


def test_two_quarters_together_above_the_limit(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "100.00", Q2)
    _file(company, Q2)
    _sale(company, filed["customer"], "3000.00", Q1)  # 630 VAT
    assert [c.required for c in vc.open_cases(company)] == [False]
    _sale(company, filed["customer"], "3000.00", Q2)
    cases = vc.open_cases(company)
    assert [str(c.period) for c in cases] == ["Q1 2025", "Q2 2025"]
    assert [c.required for c in cases] == [True, True]


# --- Box differences ----------------------------------------------------------


def test_box_by_box_difference(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "5000.50")
    _sale(company, filed["eu_customer"], "800.00", code="SEU")
    case = _case(filed["q1"])
    a = _box(case, "1a")
    assert (a.turnover_before, a.turnover_after, a.turnover_diff) == (10000, 15000, 5000)
    assert (a.vat_before, a.vat_after, a.vat_diff) == (2100, 3150, 1050)
    b = _box(case, "3b")
    assert (b.turnover_before, b.turnover_after, b.turnover_diff, b.vat_diff) == (0, 800, 800, None)
    assert _box(case, "5g").vat_diff == 1050 == case.to_pay and case.declared_before == 2100
    assert [r.box for r in case.changed_boxes] == ["1a", "3b"]
    assert [r.box for r in case.rows][-4:] == ["5a", "5b", "5c", "5g"]


def test_diff_rows_covers_private_use_and_input_vat():
    before: list[dict] = [
        {"box": "1d", "turnover": "0", "vat": "100"},
        {"box": "5b", "turnover": None, "vat": "400"},
        {"box": "5g", "turnover": None, "vat": "-300"},
    ]
    after: list[dict] = [
        {"box": "1d", "turnover": "0", "vat": "250"},
        {"box": "5b", "turnover": None, "vat": "350"},
        {"box": "5g", "turnover": None, "vat": "-100"},
    ]
    rows = {r.box: r for r in vc.diff_rows(before, after)}
    assert rows["1d"].vat_diff == 150 and rows["1d"].turnover_diff == 0
    assert rows["5b"].vat_diff == -50 and rows["5b"].turnover_diff is None
    assert rows["5g"].vat_diff == 200 and rows["5g"].is_total


# --- Routes -------------------------------------------------------------------


def test_next_return_keeps_the_postings_in_it(filed):
    company = filed["company"]
    late = _sale(company, filed["customer"], "1000.00")
    row = vc.choose_route(filed["q1"], R.NEXT_RETURN)
    assert row.route == R.NEXT_RETURN and row.links.get().entry == late.journal_entry
    q2 = period_for(company, Q2)
    assert build_return(q2).form_payable == 210
    _file(company, Q2)
    assert vc.open_cases(company) == []  # declared now


def test_suppletie_leaves_the_next_return(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "10000.00")
    _sale(company, filed["customer"], "100.00", Q2)
    q2 = period_for(company, Q2)
    assert build_return(q2).form_payable == 2121
    with pytest.raises(PostingError, match="Suppletie helper"):
        check_can_finalise(q2)
    vc.choose_route(filed["q1"], R.SUPPLETIE)
    ret = build_return(q2)
    assert ret.form_payable == 21 and ret.late_entries == []
    q2 = finalise_period(q2)
    assert q2.payable == 21
    # The suppletie's VAT is still on the VAT account, not settled with Q2.
    assert balance(company, "vat_high") == D("-2100.00")


def test_a_new_posting_reopens_the_choice(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "10000.00")
    row = vc.choose_route(filed["q1"], R.SUPPLETIE)
    _sale(company, filed["customer"], "50.00")
    case = _case(filed["q1"])
    assert case.route == R.UNDECIDED and len(case.unlinked) == 1
    with pytest.raises(PostingError, match="every posting"):
        vc.mark_suppletie_filed(row, timezone.localdate())
    assert vc.choose_route(filed["q1"], R.SUPPLETIE) == row
    assert row.links.count() == 2


def test_suppletie_needs_a_filed_return(books):
    company = books["company"]
    _sale(company, books["customer"], "100.00")
    q1 = finalise_period(period_for(company, Q1))
    _sale(company, books["customer"], "10000.00")
    with pytest.raises(PostingError, match="not marked filed"):
        vc.choose_route(q1, R.SUPPLETIE)


def test_route_refusals(filed):
    with pytest.raises(PostingError, match="no open corrections"):
        vc.choose_route(filed["q1"], R.SUPPLETIE)
    _sale(filed["company"], filed["customer"], "100.00")
    with pytest.raises(PostingError, match="future"):
        vc.choose_route(filed["q1"], R.SUPPLETIE, timezone.localdate() + dt.timedelta(days=1))
    with pytest.raises(PostingError, match="Choose"):
        vc.choose_route(filed["q1"], R.UNDECIDED)


def test_dates(filed):
    _sale(filed["company"], filed["customer"], "10000.00")
    vc.choose_route(filed["q1"], R.SUPPLETIE, dt.date(2026, 1, 5))
    case = _case(filed["q1"])
    assert case.deadline == dt.date(2026, 3, 2)
    assert case.interest_free_until == dt.date(2026, 3, 31)
    assert case.last_year == dt.date(2030, 12, 31)


def test_clear_route(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "10000.00")
    row = vc.choose_route(filed["q1"], R.SUPPLETIE)
    vc.clear_route(row)
    assert _case(filed["q1"]).route == R.UNDECIDED
    row = vc.choose_route(filed["q1"], R.SUPPLETIE)
    _file(company, Q2)
    with pytest.raises(PostingError, match="already final"):
        vc.clear_route(row)


def test_assign_a_posting_with_a_later_date(filed):
    company = filed["company"]
    entry = _sale(company, filed["customer"], "10000.00", Q3).journal_entry
    assert vc.open_cases(company) == []
    vc.assign_entry(entry, filed["q1"])
    case = _case(filed["q1"])
    assert case.required and case.net == D("2100.00")
    with pytest.raises(PostingError, match="already part"):
        vc.assign_entry(entry, filed["q1"])
    other = _sale(company, filed["customer"], "10.00", Q3).journal_entry
    with pytest.raises(PostingError, match="earlier quarter"):
        vc.assign_entry(other, period_for(company, Q2))


def test_year_end_does_not_wait_for_a_suppletie(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "10000.00", Q3)
    for day in (Q2, Q3, dt.date(2025, 11, 1)):
        _file(company, day)
    _sale(company, filed["customer"], "10000.00", Q3)
    fy = next(f for f in fiscal_years(company) if f.year == 2025)
    assert len(open_vat_quarters(fy)) == 1  # dated in 2025, reported in Q1 2026
    vc.choose_route(period_for(company, Q3), R.SUPPLETIE)
    assert open_vat_quarters(fy) == []


# --- Filing -------------------------------------------------------------------


def test_mark_filed_books_and_freezes(filed):
    company, today = filed["company"], timezone.localdate()
    _sale(company, filed["customer"], "10000.55")
    row = vc.choose_route(filed["q1"], R.SUPPLETIE)
    with pytest.raises(PostingError, match="filing date"):
        vc.mark_suppletie_filed(row, today + dt.timedelta(days=1))
    row = vc.mark_suppletie_filed(row, today, "S-1", filed["alice"])
    assert row.is_filed and row.payable == 2100 and row.net_vat == D("2100.12")
    assert balance(company, "vat_high") == 0
    assert balance(company, "vat_settlement") == D(-4200)
    assert balance(company, "rounding") == D("-0.12")
    assert vc.open_cases(company) == [] and [c.to_pay for c in vc.filed_cases(company)] == [2100]
    with pytest.raises(PostingError, match="already marked"):
        vc.mark_suppletie_filed(row, today)

    # A second correction compares with the filed suppletie, not with the first return.
    _sale(company, filed["customer"], "10000.00")
    case = _case(filed["q1"])
    assert _box(case, "1a").turnover_before == 20000 and _box(case, "1a").turnover_after == 30000
    assert case.to_pay == 2100
    vc.choose_route(filed["q1"], R.SUPPLETIE)
    with pytest.raises(PostingError, match="later correction"):
        vc.undo_filed(row)


def test_undo_filed(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "10000.00")
    row = vc.choose_route(filed["q1"], R.SUPPLETIE)
    row = vc.mark_suppletie_filed(row, timezone.localdate())
    row = vc.undo_filed(row, filed["alice"])
    assert not row.is_filed and row.payable is None
    assert balance(company, "vat_high") == D(-2100)
    assert balance(company, "vat_settlement") == D(-2100)
    assert _case(filed["q1"]).route == R.SUPPLETIE
    # The settlement posting and its reversal don't change what is declared.
    assert _case(filed["q1"]).to_pay == 2100


# --- Exports ------------------------------------------------------------------


def test_exports(filed):
    company = filed["company"]
    _sale(company, filed["customer"], "10000.00")
    case = _case(filed["q1"])
    text = copy_text(case)
    assert "1a  turnover 20.000, VAT 4.200" in text  # full amounts, not differences
    assert "VAT declared before: 2.100" in text and "Still to pay: 2.100" in text
    csv = case_csv(case).decode("utf-8-sig")
    assert "Turnover previously filed" in csv
    assert ";10000;20000;10000;2100;4200;2100" in csv
    pdf = case_pdf(case, dt.date(2026, 1, 1))
    assert pdf.startswith(b"%PDF") and pdf == case_pdf(case, dt.date(2026, 1, 1))


def test_csv_has_no_formulas():
    assert csv_bytes([["=1+1", D("-1.50"), None, "a;b"]]).decode("utf-8-sig") == (
        '\'=1+1;-1,50;;"a;b"\r\n'
    )


# --- Screens ------------------------------------------------------------------


def _url(name, *args):
    return reverse(f"books:{name}", args=args)


def test_screens_from_choice_to_filed(client, filed):
    client.force_login(filed["bob"])
    company, today = filed["company"], timezone.localdate()
    assert b"No corrections of earlier returns" in client.get(_url("vat_corrections")).content
    _sale(company, filed["customer"], "10000.00")
    assert b"Suppletie required" in client.get(_url("vat_corrections")).content
    assert b"Suppletie needed" in client.get(_url("vat_returns")).content
    q2 = client.get(_url("vat_period", 2025, 2)).content
    assert b"Separate BTW suppletie return required" in q2
    page = client.get(_url("vat_correction", 2025, 1)).content
    assert b"Separate BTW suppletie return required" in page and b"tax interest" in page
    data = {"route": "suppletie", "found_on": today.isoformat()}
    client.post(_url("vat_correction_route", 2025, 1), data)
    data = {"filed_on": today.isoformat(), "reference": "ABC"}
    r = client.post(_url("vat_correction_filed", 2025, 1), data, follow=True)
    row = VatCorrection.objects.get()
    assert row.is_filed and row.filed_by == filed["bob"]
    assert b"Suppletie filed on" in r.content and b"ABC" in r.content
    for ext in ("csv", "pdf"):
        r = client.get(_url(f"vat_correction_{ext}", 2025, 1) + f"?id={row.pk}")
        assert r.status_code == 200 and "vat-correction-2025-q1" in r["Content-Disposition"]
    client.post(_url("vat_correction_undo", 2025, 1) + f"?id={row.pk}")
    client.post(_url("vat_correction_undo", 2025, 1))
    assert not VatCorrection.objects.exists()


def test_small_correction_names_the_boxes(client, filed):
    client.force_login(filed["bob"])
    _sale(filed["company"], filed["customer"], "1000.00")
    html = client.get(_url("vat_correction", 2025, 1)).content.decode()
    assert "Can generally be corrected in your next regular VAT return" in html
    assert "Box to adjust: <strong>1a</strong> (turnover 1.000, VAT 210)" in html


def test_assign_screen(client, filed):
    client.force_login(filed["bob"])
    entry = _sale(filed["company"], filed["customer"], "1000.00", Q3).journal_entry
    data = {"number": entry.number.lower(), "period": filed["q1"].pk}
    r = client.post(_url("vat_correction_assign"), data)
    assert r.url == _url("vat_correction", 2025, 1)
    r = client.post(_url("vat_correction_assign"), {**data, "number": "nope"}, follow=True)
    assert b"no posting with this number" in r.content


def test_nothing_to_show(client, filed):
    client.force_login(filed["bob"])
    assert client.get(_url("vat_correction", 2025, 1)).status_code == 302
    assert client.get(_url("vat_correction_csv", 2025, 1)).status_code == 404
    assert client.get(_url("vat_correction", 2025, 1) + "?id=99999").status_code == 404
    assert client.get(_url("vat_correction", 2019, 1)).status_code == 404


@pytest.mark.parametrize("role", ["read_only", "accountant_read"])
def test_read_only_roles_look_and_export(client, filed, role):
    _sale(filed["company"], filed["customer"], "10000.00")
    Membership.objects.filter(company=filed["company"], user=filed["bob"]).update(role=role)
    client.force_login(filed["bob"])
    page = client.get(_url("vat_correction", 2025, 1))
    assert page.status_code == 200 and b"Save choice" not in page.content
    assert client.get(_url("vat_correction_pdf", 2025, 1)).status_code == 200
    data = {"route": "suppletie", "found_on": "2026-01-01"}
    assert client.post(_url("vat_correction_route", 2025, 1), data).status_code == 403
    assert not VatCorrection.objects.exists()


def test_isolation(client, filed):
    _sale(filed["company"], filed["customer"], "10000.00")
    vc.choose_route(filed["q1"], R.SUPPLETIE)
    with tenant_context(filed["beta"].pk, filed["carol"].pk):
        assert VatCorrection.objects.count() == VatCorrectionEntry.objects.count() == 0
    with tenant_context(filed["acme"].pk, filed["alice"].pk):
        assert VatCorrection.objects.count() == VatCorrectionEntry.objects.count() == 1
    client.force_login(filed["carol"])
    assert client.get(_url("vat_correction", 2025, 1)).status_code == 404


def test_declared_falls_back_to_the_books(books):
    """Quarters finalised before figures were stored still compare."""
    _sale(books["company"], books["customer"], "100.00")
    q1 = finalise_period(period_for(books["company"], Q1))
    stored = (q1.figures or {})["boxes"]
    VatPeriod.objects.filter(pk=q1.pk).update(figures=None)
    q1.refresh_from_db()
    assert vc.declared(q1) == stored == form_figures(build_return(q1))
