"""Fixed asset register: depreciation, KIA, booking, screens and isolation."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.books.models import FiscalYear, JournalLine, LedgerAccount
from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import fiscal_year
from ledgerax.core.rls import tenant_context
from ledgerax.fixedassets import services
from ledgerax.fixedassets.kia import TABLES, table_for
from ledgerax.fixedassets.models import DepreciationRun, FixedAsset

D = Decimal


@pytest.fixture
def laptop(books):
    """A laptop of EUR 2,400 bought 15 March 2026, 4 years, on 0210."""
    company = books["company"]
    return FixedAsset.objects.create(
        account_id=company.account_id,
        company=company,
        name="Laptop",
        ledger_account=LedgerAccount.objects.get(company=company, code="0210"),
        purchase_date=dt.date(2026, 3, 15),
        cost=D("2400.00"),
        useful_life_years=4,
    )


def test_straight_line_per_month_from_the_purchase_month(laptop):
    # March to December 2026 = 10 of 48 months.
    assert services.written_off(laptop, dt.date(2026, 12, 31)) == D("500.00")
    assert services.written_off(laptop, dt.date(2030, 12, 31)) == D("2400.00")  # never more
    assert services.book_value(laptop, dt.date(2027, 12, 31)) == D("1300.00")
    sched = services.schedule(laptop.company, 2027)
    assert sched.rows[0].opening == D("1900.00") and sched.rows[0].depreciation == D("600.00")


def test_disposal_stops_depreciation_and_empties_the_value(laptop):
    laptop.disposed_on = dt.date(2027, 7, 10)
    laptop.save()
    # 2027: January to June (the month of disposal not counted).
    assert services.schedule(laptop.company, 2027).depreciation == D("300.00")
    assert services.book_value(laptop, dt.date(2027, 12, 31)) == D("0.00")
    assert services.schedule(laptop.company, 2028).rows == []


def test_kia_follows_the_table():
    t = TABLES[2026]
    assert t.deduction(D(2900)) == 0  # at the limit: nothing
    assert t.deduction(D(10000)) == D("2800.00")
    assert t.deduction(D(100000)) == D("20072.00")
    assert t.deduction(D(142746)) == D("19316.00")  # 20,072 - 7.56% of 10,000
    assert t.deduction(D(400000)) == 0
    assert table_for(2031) == (TABLES[max(TABLES)], False)


def test_kia_counts_qualifying_assets_of_the_year_only(laptop):
    company = laptop.company
    FixedAsset.objects.create(
        account_id=company.account_id,
        company=company,
        name="Mouse",
        ledger_account=laptop.ledger_account,
        purchase_date=dt.date(2026, 4, 1),
        cost=D("80.00"),  # below EUR 450: never counts
    )
    FixedAsset.objects.create(
        account_id=company.account_id,
        company=company,
        name="Car",
        ledger_account=laptop.ledger_account,
        purchase_date=dt.date(2026, 4, 1),
        cost=D("30000.00"),
        kia_eligible=False,
    )
    FixedAsset.objects.create(
        account_id=company.account_id,
        company=company,
        name="Monitor",
        ledger_account=laptop.ledger_account,
        purchase_date=dt.date(2026, 6, 1),
        cost=D("600.00"),
    )
    k = services.kia(company, 2026)
    assert k.invested == D("3000.00") and k.deduction == D("840.00")


def test_book_and_undo_depreciation(books, laptop):
    company = books["company"]
    run = services.book_depreciation(company, 2026, books["alice"])
    assert run.amount == D("500.00") and run.entry.date == dt.date(2026, 12, 31)
    lines = {
        ln.ledger_account.system_key or ln.ledger_account.code: ln for ln in run.entry.lines.all()
    }
    assert lines["depreciation"].debit == D("500.00") and lines["0210"].credit == D("500.00")
    with pytest.raises(PostingError):
        services.book_depreciation(company, 2026)
    services.undo_depreciation(run, books["alice"])
    assert not DepreciationRun.objects.filter(company=company).exists()
    total = sum(
        (ln.debit - ln.credit for ln in JournalLine.objects.filter(ledger_account__code="4800")),
        D(0),
    )
    assert total == 0


def test_closed_year_refuses_depreciation(books, laptop):
    company = books["company"]
    fy = fiscal_year(company, 2026)
    fy.status = FiscalYear.Status.CLOSED
    fy.save(update_fields=["status"])
    with pytest.raises(PostingError):
        services.book_depreciation(company, 2026)


def test_register_screen_and_form(client, books, laptop):
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    page = client.get("/fixed-assets/2026/")
    assert page.status_code == 200 and "Laptop" in page.content.decode()
    resp = client.post(
        "/fixed-assets/new/",
        {
            "name": "Printer",
            "ledger_account": laptop.ledger_account_id,
            "purchase_date": "2026-05-01",
            "cost": "700.00",
            "residual_value": "0",
            "useful_life_years": "5",
            "kia_eligible": "on",
        },
    )
    assert resp.status_code == 302
    assert FixedAsset.objects.filter(name="Printer").exists()
    assert client.post("/fixed-assets/2026/book/").status_code == 302
    assert DepreciationRun.objects.filter(company=books["company"], year=2026).exists()


def test_assets_are_isolated_per_account(books, laptop):
    with tenant_context(books["beta"].pk):
        assert not FixedAsset.objects.exists()
    with tenant_context(books["acme"].pk):
        assert FixedAsset.objects.count() == 1
