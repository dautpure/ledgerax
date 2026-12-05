"""Vpb estimate, fiscal unity, shareholder register and dividends."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, PostingError, post_entry
from ledgerax.books.reports import balance
from ledgerax.core.rls import tenant_context
from ledgerax.corporate import dividends as divs
from ledgerax.corporate import vpb
from ledgerax.corporate.models import (
    Dividend,
    FiscalUnity,
    FiscalUnityMember,
    Shareholder,
    VpbEstimate,
)

D = Decimal


def _profit(company, amount, date=dt.date(2025, 6, 1), code="8020"):
    """Book revenue (or a loss when negative) against the bank."""
    bank = system_account(company, "bank")
    acc = LedgerAccount.objects.get(company=company, code=code)
    lines = (
        [Line(account=bank, debit=amount), Line(account=acc, credit=amount)]
        if amount > 0
        else [Line(account=acc, debit=-amount), Line(account=bank, credit=-amount)]
    )
    post_entry(company, date, "Result", lines)


@pytest.fixture
def group(books):
    """Acme Holding (parent) owning 100% of Acme Ops, both with a chart."""
    ops, hold = books["acme_ops"], books["acme_hold"]
    ops.ownership_percentage = D(100)
    ops.save()
    ensure_chart(hold)
    return {**books, "ops": ops, "hold": hold}


def test_rates_and_brackets(books):
    company = books["company"]
    _profit(company, D("250000.75"))
    est = vpb.estimate_for(company, 2025)
    calc = vpb.calculate(est)
    assert calc.rates_known
    assert calc.taxable == D(250000)  # whole euros, rounded down
    assert calc.tax_low == D("38000.00")  # 19% of 200,000
    assert calc.tax_high == D("12900.00")  # 25.8% of 50,000
    assert calc.tax == D("50900.00")
    est.non_deductible, est.loss_offset, est.provisional_paid = D(1000), D(51000), D(30000)
    calc = vpb.calculate(est)
    assert calc.taxable == D(200000) and calc.tax == D("38000.00")
    assert calc.to_pay == D("8000.00")
    assert vpb.rates_for(2031) == (vpb.RATES[2026], False)


def test_loss_gives_no_tax(books):
    company = books["company"]
    _profit(company, D(-500), code="4300")
    calc = vpb.calculate(vpb.estimate_for(company, 2025))
    assert calc.tax == 0 and calc.loss == D(500)
    with pytest.raises(PostingError, match="no Vpb"):
        vpb.book_provision(calc.estimate)


def test_book_and_undo_provision(books):
    company = books["company"]
    _profit(company, D(10000))
    est = vpb.estimate_for(company, 2025)
    entry = vpb.book_provision(est, books["alice"])
    assert entry.date == dt.date(2025, 12, 31) and entry.source == JournalEntry.Source.TAX
    assert balance(company, "vpb_payable") == D("-1900.00")
    # Booking the cost doesn't change the estimate (it works from the result before tax).
    assert vpb.calculate(est).tax == D("1900.00")
    with pytest.raises(PostingError, match="already booked"):
        vpb.book_provision(est)
    vpb.undo_provision(est)
    assert balance(company, "vpb_payable") == 0 and est.provision_entry is None


def test_fiscal_unity_combines_and_drops_participation_income(group):
    ops, hold = group["ops"], group["hold"]
    _profit(ops, D(300000))
    _profit(hold, D(5000), code="9100")  # dividend from a subsidiary: exempt
    _profit(hold, D(-1000), code="4300")
    unity = FiscalUnity.objects.create(account=hold.account, parent=hold, start_year=2025)
    FiscalUnityMember.objects.create(account=hold.account, unity=unity, company=ops)
    calc = vpb.calculate(vpb.estimate_for(hold, 2025))
    assert calc.unity == unity and len(calc.members) == 2
    assert calc.result_before_tax == D(304000)
    assert calc.participation_exemption == D(5000)
    assert calc.taxable == D(299000)
    member = vpb.calculate(vpb.estimate_for(ops, 2025))
    assert member.parent_unity == unity
    with pytest.raises(PostingError, match="the parent books"):
        vpb.book_provision(member.estimate)
    unity.start_year = 2026
    unity.save()
    assert vpb.calculate(vpb.estimate_for(hold, 2025)).unity is None


def test_register_syncs_with_the_group(group):
    ops, hold = group["ops"], group["hold"]
    divs.sync_group_shareholder(ops)
    row = Shareholder.objects.get(company=ops)
    assert row.holding == hold and row.percentage == 100 and row.exempt_from_dividend_tax
    ops.ownership_percentage = D(60)
    ops.save()
    divs.sync_group_shareholder(ops)
    row.refresh_from_db()
    assert row.percentage == 60
    divs.sync_group_shareholder(hold)  # no parent: nothing happens
    assert not Shareholder.objects.filter(company=hold).exists()


def _dividend(company, gross, **kw):
    return Dividend.objects.create(
        account=company.account,
        company=company,
        number=divs.new_number(company, 2026),
        fiscal_year=2025,
        decision_date=kw.pop("decision", dt.date(2026, 6, 1)),
        payable_date=dt.date(2026, 6, 15),
        gross_amount=D(gross),
        liquidity_confirmed=kw.pop("liquidity_confirmed", True),
        **kw,
    )


def test_split_withholds_tax_for_private_shareholders(group):
    ops = group["ops"]
    ops.ownership_percentage = D(60)
    ops.save()
    divs.sync_group_shareholder(ops)
    Shareholder.objects.create(account=ops.account, company=ops, name="J. Jansen", percentage=40)
    d = _dividend(ops, "1000.01")
    shares = divs.split(d)
    assert [s.gross for s in shares] == [D("600.01"), D("400.00")]
    assert sum(s.gross for s in shares) == D("1000.01")
    hold_share, private = shares
    assert hold_share.exempt and hold_share.tax == 0
    assert not private.exempt and private.tax == D("60.00") and private.net == D("340.00")
    assert d.number == "DIV2026-01"
    assert divs.tax_due_date(d) == dt.date(2026, 7, 15)


def test_check_blocks_without_reserves_register_or_confirmation(group):
    ops = group["ops"]
    d = _dividend(ops, "500", liquidity_confirmed=False)
    problems = " ".join(divs.check(d))
    assert "adds up to 0%" in problems
    assert "free reserves" in problems
    assert "uitkeringstoets" in problems
    with pytest.raises(PostingError):
        divs.book(d)


def test_book_posts_in_both_companies_and_undo_reverses(group):
    ops, hold = group["ops"], group["hold"]
    _profit(ops, D(10000))
    divs.sync_group_shareholder(ops)
    d = _dividend(ops, "4000")
    assert divs.check(d) == []
    divs.book(d, group["alice"])
    d.refresh_from_db()
    assert d.is_booked and d.distributable == D(10000)
    assert divs.free_reserves(ops, d.decision_date) == D(6000)
    assert balance(ops, "group_current") == D(-4000)
    assert balance(ops, "dividend_tax") == 0
    assert balance(hold, "group_current") == D(4000)
    assert balance(hold, "participation_income") == D(-4000)
    share = d.shares.get()
    assert share.holding_entry.company == hold
    with pytest.raises(PostingError, match="already booked"):
        divs.book(d)
    divs.undo(d)
    d.refresh_from_db()
    assert not d.is_booked and not d.shares.exists()
    assert balance(ops, "group_current") == 0 and balance(hold, "participation_income") == 0


def test_private_dividend_books_tax_and_payable(books):
    company = books["company"]
    _profit(company, D(2000))
    Shareholder.objects.create(
        account=company.account, company=company, name="DGA", percentage=100, is_director=True
    )
    d = _dividend(company, "1000")
    divs.book(d)
    assert balance(company, "dividend_payable") == D(-850)
    assert balance(company, "dividend_tax") == D(-150)
    assert balance(company, "retained_earnings") == D(1000)


def test_corporate_rows_are_isolated(group):
    ops = group["ops"]
    divs.sync_group_shareholder(ops)
    _dividend(ops, "1")
    vpb.estimate_for(ops, 2025)
    with tenant_context(group["beta"].pk):
        assert not Shareholder.objects.exists()
        assert not Dividend.objects.exists()
        assert not VpbEstimate.objects.exists()
    with tenant_context(group["acme"].pk):
        assert Dividend.objects.count() == 1
