"""Tax set-aside: the target per legal form, what is reserved, free cash, screens."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.bank.models import BankAccount, BankTransaction
from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import LedgerAccount
from ledgerax.books.posting import Line, post_entry
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.corporate.models import VpbEstimate
from ledgerax.demo.factories import CompanyFactory, MembershipFactory
from ledgerax.owner.models import IncomeTaxYear
from ledgerax.reserves.forms import SettingForm
from ledgerax.reserves.models import ReserveMove, ReserveSetting
from ledgerax.reserves.services import (
    ReserveError,
    record_move,
    reserve_for,
    suggested_setting,
    transfer_code,
)
from ledgerax.tenancy.models import Company, Membership
from ledgerax.web.figures import free_cash, key_figures

D = Decimal
TODAY = dt.date(2026, 11, 20)
SAVINGS = "NL91ABNA0417164300"
MAIN = "NL20INGB0001234567"


@pytest.fixture
def sole(two_tenants):
    """Alice's eenmanszaak with a chart."""
    company: Company = CompanyFactory(  # type: ignore[assignment]
        account=two_tenants["acme"],
        name="Alice Advies",
        legal_form=Company.LegalForm.EENMANSZAAK,
        iban=MAIN,
    )
    MembershipFactory(company=company, user=two_tenants["alice"], role=Membership.Role.OWNER)
    ensure_chart(company)
    return company


def sale(company, day, net):
    """Book a cash sale with 21% VAT."""
    net = D(net)
    vat = (net * D("0.21")).quantize(D("0.01"))
    return post_entry(
        company,
        day,
        "Sale",
        [
            Line(system_account(company, "bank"), debit=net + vat),
            Line(
                LedgerAccount.objects.get(company=company, code="8000"),
                credit=net,
                vat_code="S21",
            ),
            Line(system_account(company, "vat_high"), credit=vat, vat_code="S21"),
        ],
    )


def setting(company, **kw):
    """Choose where the tax money is."""
    kw = {"iban": SAVINGS, **kw}
    return ReserveSetting.objects.create(account_id=company.account_id, company=company, **kw)


def parts(company):
    return {p.label: p.amount for p in reserve_for(company, TODAY).parts}


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


# --- The target --------------------------------------------------------------


def test_nothing_booked_means_nothing_to_set_aside(sole):
    r = reserve_for(sole, TODAY)
    assert (r.target, r.on_track, r.percent, r.description) == (D(0), True, 100, "Tax reserve")
    assert not IncomeTaxYear.objects.exists()  # looking doesn't create an estimate


def test_all_unpaid_vat_counts_not_only_this_quarter(sole):
    sale(sole, dt.date(2026, 8, 5), 1000)
    sale(sole, dt.date(2026, 11, 5), 2000)
    p = parts(sole)
    assert p["VAT Q3 2026"] == D("210.00")
    assert p["VAT Q4 2026"] == D("420.00")
    assert reserve_for(sole, TODAY).description.startswith("Reserve VAT Q3 2026, Q4 2026")


def test_finalised_vat_counts_until_it_is_paid(sole, two_tenants):
    account = system_account(sole, "vat_settlement")
    bank = system_account(sole, "bank")
    cost = LedgerAccount.objects.get(company=sole, code="4300")
    post_entry(sole, TODAY, "Settled", [Line(cost, debit=D(300)), Line(account, credit=D(300))])
    assert parts(sole)["VAT returns finalised, not paid yet"] == D(300)
    post_entry(sole, TODAY, "Paid", [Line(account, debit=D(300)), Line(bank, credit=D(300))])
    assert "VAT returns finalised, not paid yet" not in parts(sole)


def test_a_refund_never_lowers_the_target(sole):
    sale(sole, dt.date(2026, 11, 5), 1000)
    sale(sole, dt.date(2026, 8, 5), -5000)  # Q3 comes back: €1,050
    r = reserve_for(sole, TODAY)
    assert r.vat == D("210.00")


def test_income_tax_less_provisional_payments(sole, two_tenants):
    sale(sole, dt.date(2026, 11, 5), 80000)
    before = reserve_for(sole, TODAY)
    assert before.tax_name == "IB/Zvw"
    assert before.tax > D(5000)
    assert before.description == "Reserve VAT Q4 2026 + IB 2026"
    IncomeTaxYear.objects.create(
        account_id=sole.account_id,
        company=sole,
        year=2026,
        owner=two_tenants["alice"],
        provisional_paid=D(4000),
    )
    assert before.tax - reserve_for(sole, TODAY).tax == D(4000)
    IncomeTaxYear.objects.update(provisional_paid=D(90000))
    assert reserve_for(sole, TODAY).tax == D(0)  # an income tax refund doesn't count either


def test_last_years_tax_counts_when_there_are_books(sole):
    sale(sole, dt.date(2025, 6, 5), 80000)
    assert "Income tax and Zvw 2025" in parts(sole)
    assert "Income tax and Zvw 2026" not in parts(sole)


def test_bv_reserves_vpb_and_never_more_than_is_open_once_booked(two_tenants):
    bv: Company = CompanyFactory(  # type: ignore[assignment]
        account=two_tenants["acme"], legal_form=Company.LegalForm.BV
    )
    ensure_chart(bv)
    entry = sale(bv, dt.date(2026, 11, 5), 10000)
    r = reserve_for(bv, TODAY)
    assert (r.tax_name, r.tax) == ("Vpb", D(1900))
    assert r.description == "Reserve VAT Q4 2026 + Vpb 2026"
    VpbEstimate.objects.create(
        account_id=bv.account_id, company=bv, year=2026, provision_entry=entry
    )
    assert reserve_for(bv, TODAY).tax == D(0)  # booked, and nothing open on 1800


# --- What is put aside -------------------------------------------------------


def test_moves_progress_and_surplus(sole, two_tenants):
    sale(sole, dt.date(2026, 11, 5), 1000)
    target = reserve_for(sole, TODAY).target
    record_move(sole, D(100), "Reserve", two_tenants["alice"])
    r = reserve_for(sole, TODAY)
    assert (r.reserved, r.on_track, r.to_transfer) == (D(100), False, target - 100)
    record_move(sole, target, "Reserve", two_tenants["alice"])
    r = reserve_for(sole, TODAY)
    assert (r.on_track, r.surplus, r.to_transfer) == (True, D(100), D(0))
    assert AuditEvent.objects.filter(action="reserve.move").count() == 2


def test_one_cent_short_is_under_reserved(sole, two_tenants):
    sale(sole, dt.date(2026, 11, 5), 1000)
    record_move(sole, reserve_for(sole, TODAY).target - D("0.01"), "", two_tenants["alice"])
    r = reserve_for(sole, TODAY)
    assert (r.on_track, r.percent) == (False, 99)


def test_refused_moves(sole, two_tenants):
    alice = two_tenants["alice"]
    with pytest.raises(ReserveError):
        record_move(sole, D(0), "", alice)
    with pytest.raises(ReserveError):
        record_move(sole, D(-1), "", alice)
    record_move(sole, D(50), "", alice, seen=D(0))
    with pytest.raises(ReserveError):  # the second click
        record_move(sole, D(50), "", alice, seen=D(0))
    assert reserve_for(sole, TODAY).reserved == D(50)


# --- Free cash ---------------------------------------------------------------


def cash(company):
    return free_cash(key_figures(company, TODAY), reserve_for(company, TODAY))


def test_marking_alone_never_changes_the_free_cash(sole, two_tenants):
    sale(sole, dt.date(2026, 11, 5), 1000)
    setting(sole)
    before = cash(sole)
    assert before.net == before.bank - before.payable - before.vat - before.tax
    record_move(sole, D(100), "", two_tenants["alice"])
    assert cash(sole) == before


def test_own_savings_account_is_not_taken_off_twice(sole):
    sale(sole, dt.date(2026, 11, 5), 1000)
    setting(sole)
    before = cash(sole).net
    ledger = LedgerAccount.objects.create(
        account_id=sole.account_id,
        company=sole,
        code="1110",
        name="Savings",
        type=LedgerAccount.Type.ASSET,
    )
    BankAccount.objects.create(
        account_id=sole.account_id, company=sole, name="S", iban=SAVINGS, ledger_account=ledger
    )
    transit, bank = system_account(sole, "transit"), system_account(sole, "bank")
    arrived = [Line(ledger, debit=D(150)), Line(transit, credit=D(150))]
    post_entry(sole, TODAY, "Arrived", arrived)
    # Only the savings side is linked: the bank balance still holds the money.
    assert (cash(sole).set_aside, cash(sole).net) == (D(0), before)
    post_entry(sole, TODAY, "Left", [Line(transit, debit=D(150)), Line(bank, credit=D(150))])
    assert (cash(sole).set_aside, cash(sole).net) == (D(150), before)


def test_savings_account_outside_ledgerax_counts_linked_bank_lines(sole):
    sale(sole, dt.date(2026, 11, 5), 1000)
    setting(sole)
    account = BankAccount.objects.create(
        account_id=sole.account_id,
        company=sole,
        name="Main",
        iban=MAIN,
        ledger_account=system_account(sole, "bank"),
    )
    for n, (amount, status) in enumerate([(-100, "matched"), (-70, "unmatched"), (30, "matched")]):
        BankTransaction.objects.create(
            account_id=sole.account_id,
            company=sole,
            bank_account=account,
            date=TODAY,
            amount=D(amount),
            counterparty_iban=SAVINGS,
            status=status,
            fingerprint=str(n),
        )
    assert reserve_for(sole, TODAY).moved == D(70)
    ReserveSetting.objects.update(kind="pot", iban="")
    assert reserve_for(sole, TODAY).moved == D(0)


# --- Settings and QR code ----------------------------------------------------


@pytest.mark.parametrize(
    ("data", "ok"),
    [
        ({"kind": "account", "iban": "nl91 abna 0417 1643 00"}, True),
        ({"kind": "account", "iban": "NL92ABNA0417164300"}, False),
        ({"kind": "account", "iban": ""}, False),
        ({"kind": "account", "iban": MAIN}, False),
        ({"kind": "pot", "iban": "whatever"}, True),
    ],
)
def test_setting_form(sole, data, ok):
    form = SettingForm(data, instance=suggested_setting(sole))
    assert form.is_valid() is ok
    if ok:
        assert form.save().iban == ("" if data["kind"] == "pot" else SAVINGS)


def test_qr_code_only_for_a_savings_account(sole):
    sale(sole, dt.date(2026, 11, 5), 1000)
    assert transfer_code(reserve_for(sole, TODAY), D(10)) is None
    s = setting(sole)
    code = transfer_code(reserve_for(sole, TODAY), D(10))
    assert code is not None
    assert code.amount == D(10)
    assert transfer_code(reserve_for(sole, TODAY), D(0)) is None
    s.kind = "pot"
    s.save()
    assert transfer_code(reserve_for(sole, TODAY), D(10)) is None


# --- Screens and access ------------------------------------------------------


def test_screen_from_choice_to_on_track(client, sole, two_tenants):
    sale(sole, dt.date.today(), 1000)
    login(client, two_tenants["alice"], sole)
    url, move = reverse("reserves:overview"), reverse("reserves:move")
    page = client.get(url).content.decode()
    assert "Under-reserved" in page
    assert "Choose first where you keep the tax money" in page
    client.post(move, {"amount": "10", "seen": "0", "action": "put"})
    assert not ReserveMove.objects.exists()
    client.post(url, {"kind": "account", "iban": SAVINGS, "holder": ""})
    page = client.get(url).content.decode()
    assert SAVINGS in page
    assert "<svg" in page
    assert "Mark as reserved" in page
    target = reserve_for(sole).target
    for _ in range(2):  # a double click records it once
        client.post(move, {"amount": str(target), "seen": "0", "action": "put"})
    assert ReserveMove.objects.get().amount == target
    assert "On track" in client.get(url).content.decode()
    dashboard = client.get(reverse("web:dashboard")).content.decode()
    assert "On track" in dashboard
    assert "reserved IB/Zvw (provisional)" in dashboard
    client.post(move, {"amount": "10", "seen": str(target), "action": "take"})
    assert reserve_for(sole).reserved == target - 10


def test_look_only_people_can_see_but_not_change(client, sole, two_tenants):
    sale(sole, dt.date.today(), 1000)
    setting(sole)
    Membership.objects.filter(company=sole).update(role=Membership.Role.ACCOUNTANT_READ)
    two_tenants["alice"].account_links.update(is_admin=False)
    login(client, two_tenants["alice"], sole)
    page = client.get(reverse("reserves:overview"))
    assert page.status_code == 200
    assert "Mark as reserved" not in page.content.decode()
    data = {"amount": "10", "seen": "0", "action": "put"}
    assert client.post(reverse("reserves:move"), data).status_code == 403
    assert not ReserveMove.objects.exists()


def test_reserves_are_isolated_per_account(sole, two_tenants):
    setting(sole)
    record_move(sole, D(10), "", two_tenants["alice"])
    with tenant_context(two_tenants["beta"].pk):
        assert not ReserveSetting.objects.exists()
        assert not ReserveMove.objects.exists()
    with tenant_context(two_tenants["acme"].pk):
        assert ReserveSetting.objects.count() == 1
        assert ReserveMove.objects.count() == 1
