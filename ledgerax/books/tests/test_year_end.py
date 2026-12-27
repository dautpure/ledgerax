"""Year-end close: the closing entry, the year lock, reopening and the annual accounts."""

import datetime as dt
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from ledgerax.books import annual_accounts, year_end
from ledgerax.books.chart import system_account
from ledgerax.books.models import FiscalYear, JournalEntry, LedgerAccount, VatPeriod
from ledgerax.books.posting import Line, PostingError, post_entry
from ledgerax.books.reports import balance
from ledgerax.core.rls import tenant_context
from ledgerax.corporate import vpb

D = Decimal


def _book(company, date, revenue, cost=None):
    """Post a sale to the bank and, optionally, a cost paid from the bank."""
    bank = system_account(company, "bank")
    post_entry(
        company,
        date,
        "Sale",
        [
            Line(account=bank, debit=revenue),
            Line(
                account=LedgerAccount.objects.get(company=company, code="8020"),
                credit=revenue,
                vat_code="S0",
            ),
        ],
    )
    if cost:
        post_entry(
            company,
            date,
            "Cost",
            [
                Line(account=LedgerAccount.objects.get(company=company, code="4300"), debit=cost),
                Line(account=bank, credit=cost),
            ],
        )


@pytest.fixture
def fy2025(books):
    """Acme Ops with a 2025 profit of 600 (1000 revenue, 400 cost) and a 2026 sale of 50."""
    company = books["company"]
    _book(company, dt.date(2025, 3, 10), D(1000), D(400))
    _book(company, dt.date(2026, 2, 1), D(50))
    VatPeriod.objects.filter(company=company).update(status=VatPeriod.Status.FILED)
    return year_end.fiscal_year(company, 2025)


def test_add_months_keeps_month_ends():
    assert year_end.add_months(dt.date(2026, 1, 31), 1) == dt.date(2026, 2, 28)
    assert year_end.add_months(dt.date(2026, 12, 31), 5) == dt.date(2027, 5, 31)
    assert year_end.add_months(dt.date(2026, 3, 15), -3) == dt.date(2025, 12, 15)


def test_year_bounds_follow_the_start_month(books):
    company = books["company"]
    assert year_end.year_bounds(company, 2026) == (dt.date(2026, 1, 1), dt.date(2026, 12, 31))
    company.fiscal_year_start_month = 7
    assert year_end.year_bounds(company, 2026) == (dt.date(2026, 7, 1), dt.date(2027, 6, 30))
    assert year_end.year_of(company, dt.date(2027, 3, 1)) == 2026


def test_close_books_result_to_reserves_and_locks(fy2025, books):
    company = books["company"]
    assert year_end.net_result(company, fy2025.start, fy2025.end) == D(600)
    year_end.close_year(fy2025, books["alice"])
    fy2025.refresh_from_db()
    assert fy2025.is_closed and fy2025.closing_entry.source == JournalEntry.Source.CLOSING
    assert balance(company, "retained_earnings") == D(-600)  # a credit of 600
    # Every P&L account is zero at the year end, the result for the year stays visible.
    assert year_end.net_result(company, fy2025.start, fy2025.end) == D(600)
    with pytest.raises(PostingError, match="FY2025 is closed"):
        _book(company, dt.date(2025, 6, 1), D(10))
    _book(company, dt.date(2026, 6, 1), D(10))  # the next year is open


def test_database_refuses_entries_in_a_closed_year(fy2025, books):
    year_end.close_year(fy2025)
    company = books["company"]
    with pytest.raises(IntegrityError, match="closed"), transaction.atomic():
        JournalEntry.objects.create(
            account=company.account,
            company=company,
            number="JE2025-9999",
            date=dt.date(2025, 5, 5),
            description="Sneaky",
        )


def test_close_blockers(books):
    company = books["company"]
    _book(company, dt.date(2025, 3, 10), D(100))
    fy = year_end.fiscal_year(company, 2025)
    reasons = year_end.close_blockers(fy)
    assert any("Finalise the VAT return for Q1 2025" in r for r in reasons)
    running = year_end.fiscal_year(company, dt.date.today().year)
    assert any("close it after it ends" in r for r in year_end.close_blockers(running))
    _book(company, dt.date(2024, 3, 10), D(100))
    VatPeriod.objects.filter(company=company).update(status=VatPeriod.Status.LOCKED)
    year_end.fiscal_year(company, 2024)
    assert any("Close FY2024 first" in r for r in year_end.close_blockers(fy))
    with pytest.raises(PostingError):
        year_end.close_year(fy)


def test_reopen_reverses_and_adoption_blocks_reopening(fy2025, books):
    company = books["company"]
    year_end.close_year(fy2025)
    year_end.reopen_year(fy2025)
    assert not fy2025.is_closed and fy2025.closing_entry is None
    assert balance(company, "retained_earnings") == 0
    year_end.close_year(fy2025)
    year_end.record_filing(fy2025, adopted_on=dt.date(2026, 5, 20), kvk_filed_on=None)
    with pytest.raises(PostingError, match="adopted"):
        year_end.reopen_year(fy2025)


def test_record_filing_checks_dates(fy2025):
    with pytest.raises(PostingError, match="Close"):
        year_end.record_filing(fy2025, adopted_on=dt.date(2026, 5, 1), kvk_filed_on=None)
    year_end.close_year(fy2025)
    with pytest.raises(PostingError, match="after they are adopted"):
        year_end.record_filing(fy2025, adopted_on=None, kvk_filed_on=dt.date(2026, 5, 1))
    with pytest.raises(PostingError, match="after the year ended"):
        year_end.record_filing(fy2025, adopted_on=dt.date(2025, 12, 1), kvk_filed_on=None)
    with pytest.raises(PostingError, match="before the adoption"):
        year_end.record_filing(
            fy2025, adopted_on=dt.date(2026, 5, 10), kvk_filed_on=dt.date(2026, 5, 1)
        )
    year_end.record_filing(
        fy2025, adopted_on=dt.date(2026, 5, 10), kvk_filed_on=dt.date(2026, 5, 12)
    )
    assert FiscalYear.objects.get(pk=fy2025.pk).kvk_filed_on == dt.date(2026, 5, 12)


def test_annual_accounts_balance_before_and_after_closing(fy2025, books):
    company = books["company"]
    fy2026 = year_end.fiscal_year(company, 2026)
    for closed in (False, True):
        aa = annual_accounts.build(fy2025)
        assert aa.total_assets == aa.total_equity_liabilities
        assert aa.net_result[0] == D(600)
        assert aa.total_assets[0] == D(600)  # bank
        nxt = annual_accounts.build(fy2026)
        assert nxt.has_prior and nxt.net_result == (D(50), D(600))
        assert nxt.total_assets == nxt.total_equity_liabilities == (D(650), D(600))
        labels = [r.label for r in nxt.equity.rows]
        if closed:
            assert "Undistributed results of earlier years" not in labels
        else:
            assert "Undistributed results of earlier years" in labels
            year_end.close_year(fy2025)
    titles = [s.title for s, _ in annual_accounts.build(fy2025).income]
    assert titles == ["Revenue", "Other operating expenses"]


def test_fiscal_years_are_isolated_per_account(fy2025, books):
    year_end.close_year(fy2025)
    with tenant_context(books["beta"].pk):
        assert not FiscalYear.objects.exists()
    with tenant_context(books["acme"].pk):
        assert FiscalYear.objects.filter(status="closed").count() == 1


def test_booked_vpb_stays_visible_without_the_module(client, fy2025, books, two_tenants):
    company = books["company"]
    vpb.book_provision(vpb.estimate_for(company, 2025))
    company.legal_form = company.LegalForm.STICHTING
    company.save(update_fields=["legal_form"])
    client.force_login(two_tenants["alice"])
    client.post("/switch-company/", {"company_id": company.pk, "next": "/"})
    assert "Corporate income tax booked" in client.get("/year-end/2025/").content.decode()
    assert "Corporate income tax booked" not in client.get("/year-end/2026/").content.decode()
