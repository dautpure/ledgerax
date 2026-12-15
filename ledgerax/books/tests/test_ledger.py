"""Ledger rules: balanced entries, append-only, numbering, VAT periods, isolation."""

import datetime as dt
from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from ledgerax.books.chart import DEFAULT_CHART, ensure_chart, system_account
from ledgerax.books.models import JournalEntry, JournalLine, LedgerAccount, VatPeriod
from ledgerax.books.posting import Line, PostingError, next_number, post_entry, reverse_entry
from ledgerax.books.reports import account_ledger, balance, trial_balance, vat_summary
from ledgerax.core.money import money, vat_in_gross, vat_on_net
from ledgerax.core.rls import RlsContext, set_context, tenant_context

D = Decimal


def _acc(company, key):
    return system_account(company, key)


def _simple(company, amount="100.00", date=dt.date(2026, 11, 3)):
    return post_entry(
        company,
        date,
        "Owner pays in capital",
        [
            Line(_acc(company, "bank"), debit=D(amount)),
            Line(_acc(company, "share_capital"), credit=D(amount)),
        ],
    )


def test_money_helpers():
    assert money("2.345") == D("2.35")
    assert money(D("-2.345")) == D("-2.35")
    assert vat_on_net(D("99.99"), D(21)) == D("21.00")
    assert vat_in_gross(D("121.00"), D(21)) == D("21.00")
    with pytest.raises(TypeError):
        money(1.5)  # type: ignore[arg-type]


def test_default_chart_is_created_once(books):
    company = books["company"]
    expected = [t for t in DEFAULT_CHART if not t.forms or company.legal_form in t.forms]
    assert len(expected) < len(DEFAULT_CHART)  # owner-only accounts are left out of a BV
    assert LedgerAccount.objects.filter(company=company).count() == len(expected)
    assert ensure_chart(company) == 0
    keys = set(LedgerAccount.objects.exclude(system_key="").values_list("system_key", flat=True))
    assert {"bank", "receivables", "payables", "vat_high", "vat_input", "dga_current"} <= keys


def test_ensure_chart_restores_missing_system_account(books):
    company = books["company"]
    LedgerAccount.objects.filter(company=company, system_key="cash").update(system_key="")
    assert ensure_chart(company) == 1
    assert _acc(company, "cash").code == "10009"


def test_post_entry_numbers_and_period(books):
    company = books["company"]
    e1 = _simple(company)
    e2 = _simple(company, "50")
    assert (e1.number, e2.number) == ("JE2026-0001", "JE2026-0002")
    assert str(e1.vat_period) == "Q4 2026"
    assert e1.vat_period.start == dt.date(2026, 10, 1)
    assert e1.vat_period.end == dt.date(2026, 12, 31)
    assert e1.vat_period.due_date == dt.date(2027, 1, 31)
    assert e1.total == D("100.00")


def test_vat_period_dates():
    p = VatPeriod(year=2026, quarter=1)
    assert (p.start, p.end, p.due_date) == (
        dt.date(2026, 1, 1),
        dt.date(2026, 3, 31),
        dt.date(2026, 4, 30),
    )


def test_unbalanced_is_refused_in_code(books):
    company = books["company"]
    with pytest.raises(PostingError, match="must be equal"):
        post_entry(
            company,
            dt.date(2026, 11, 3),
            "x",
            [Line(_acc(company, "bank"), debit=D(10)), Line(_acc(company, "cash"), credit=D(9))],
        )
    with pytest.raises(PostingError, match="two lines"):
        post_entry(company, dt.date(2026, 11, 3), "x", [Line(_acc(company, "bank"), debit=D(1))])


def test_negative_amounts_flip_sides(books):
    company = books["company"]
    entry = post_entry(
        company,
        dt.date(2026, 11, 3),
        "flip",
        [Line(_acc(company, "bank"), debit=D(-5)), Line(_acc(company, "cash"), debit=D(5))],
    )
    bank = entry.lines.get(ledger_account__system_key="bank")
    assert (bank.debit, bank.credit) == (D(0), D(5))


def test_account_of_other_company_is_refused(books):
    company = books["company"]
    ensure_chart(books["acme_hold"])
    with pytest.raises(PostingError, match="another company"):
        post_entry(
            company,
            dt.date(2026, 11, 3),
            "x",
            [
                Line(_acc(company, "bank"), debit=D(1)),
                Line(_acc(books["acme_hold"], "cash"), credit=D(1)),
            ],
        )


def test_database_rejects_unbalanced_entry(books):
    company = books["company"]
    entry = _simple(company)
    with pytest.raises(DatabaseError, match="not balanced"), transaction.atomic():
        JournalLine.objects.create(
            account=company.account, entry=entry, ledger_account=_acc(company, "cash"), debit=D(1)
        )
        connection.cursor().execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_database_rejects_line_on_both_sides(books):
    company = books["company"]
    entry = _simple(company)
    with pytest.raises(IntegrityError), transaction.atomic():
        JournalLine.objects.create(
            account=company.account,
            entry=entry,
            ledger_account=_acc(company, "cash"),
            debit=D(1),
            credit=D(1),
        )


def test_posted_entries_are_append_only(books):
    company = books["company"]
    entry = _simple(company)
    with tenant_context(company.account_id):
        with pytest.raises(DatabaseError, match="cannot be changed"), transaction.atomic():
            JournalLine.objects.filter(entry=entry).update(debit=D(1))
        with pytest.raises(DatabaseError, match="cannot be changed"), transaction.atomic():
            JournalEntry.objects.filter(pk=entry.pk).update(description="edited")
        with pytest.raises(DatabaseError, match="cannot be changed"), transaction.atomic():
            JournalEntry.objects.filter(pk=entry.pk).delete()


def test_reversal(books):
    company = books["company"]
    entry = _simple(company)
    rev = reverse_entry(entry)
    assert rev.reversal_of == entry
    assert balance(company, "bank") == D(0)
    with pytest.raises(PostingError):
        reverse_entry(entry)


def test_closed_period_keeps_plain_postings_and_moves_vat_to_next_open_quarter(books):
    company = books["company"]
    entry = _simple(company)
    period = entry.vat_period
    VatPeriod.objects.filter(pk=period.pk).update(status=VatPeriod.Status.FILED)
    # No VAT lines: stays in the quarter of its date.
    assert _simple(company).vat_period_id == period.pk
    # VAT lines: reported in the next open quarter (a late correction).
    late = post_entry(
        company,
        entry.date,
        "Late invoice",
        [
            Line(system_account(company, "receivables"), debit=D("121")),
            Line(system_account(company, "revenue"), credit=D("100"), vat_code="S21"),
            Line(system_account(company, "vat_high"), credit=D("21"), vat_code="S21"),
        ],
    )
    nxt = late.vat_period
    assert nxt is not None
    assert nxt.is_open and (nxt.year, nxt.quarter) > (period.year, period.quarter)
    assert late.date == entry.date


def test_number_sequence_is_per_company_and_key(books):
    company, other = books["company"], books["acme_hold"]
    assert [next_number(company, "x"), next_number(company, "x"), next_number(other, "x")] == [
        1,
        2,
        1,
    ]
    assert next_number(company, "y") == 1


def test_trial_balance_and_account_ledger(books):
    company = books["company"]
    _simple(company, "100", dt.date(2026, 10, 5))
    _simple(company, "40", dt.date(2026, 11, 5))
    rows = trial_balance(company)
    assert sum(r.debit for r in rows) == sum(r.credit for r in rows) == D("140.00")
    capital = next(r for r in rows if r.account.system_key == "share_capital")
    assert capital.natural_balance == D("140.00")
    opening, lines = account_ledger(_acc(company, "bank"), start=dt.date(2026, 11, 1))
    assert opening == D("100.00")
    assert lines[-1][1] == D("140.00")


def test_vat_summary_counts_sales_and_reverse_charge(books):
    company = books["company"]
    rev, vat_high = _acc(company, "revenue"), _acc(company, "vat_high")
    ar, vat_in, vat_rc = (
        _acc(company, "receivables"),
        _acc(company, "vat_input"),
        _acc(company, "vat_reverse"),
    )
    cost = LedgerAccount.objects.get(company=company, code="4310")
    ap = _acc(company, "payables")
    d = dt.date(2026, 11, 3)
    post_entry(
        company,
        d,
        "sale",
        [
            Line(ar, debit=D("121.00")),
            Line(rev, credit=D(100), vat_code="S21"),
            Line(vat_high, credit=D(21), vat_code="S21"),
        ],
    )
    post_entry(
        company,
        d,
        "EU purchase",
        [
            Line(cost, debit=D(50), vat_code="PEU"),
            Line(vat_in, debit=D("10.50"), vat_code="PEU"),
            Line(vat_rc, credit=D("10.50"), vat_code="PEU"),
            Line(ap, credit=D(50)),
        ],
    )
    boxes, payable = vat_summary(VatPeriod.objects.get(company=company, year=2026, quarter=4))
    by_box = {b.box: b for b in boxes}
    assert (by_box["1a"].turnover, by_box["1a"].vat) == (D(100), D(21))
    assert (by_box["4b"].turnover, by_box["4b"].vat) == (D(50), D("10.50"))
    assert by_box["5b"].vat == D("10.50")
    assert payable == D(21)


@pytest.mark.parametrize("model", [LedgerAccount, VatPeriod, JournalEntry, JournalLine])
def test_ledger_rows_are_isolated(books, model):
    _simple(books["company"])
    with tenant_context(books["beta"].pk):
        assert model.objects.count() == 0
    with tenant_context(books["acme"].pk):
        assert model.objects.exists()


def test_cannot_post_into_another_account(books):
    company = books["company"]
    set_context(RlsContext(account_id=books["beta"].pk))
    with pytest.raises(DatabaseError), transaction.atomic():
        JournalEntry.objects.create(
            account=company.account,
            company=company,
            number="X",
            date=dt.date(2026, 1, 1),
            description="sneaky",
        )
