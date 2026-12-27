"""Accountant pack: contents, open items on the last day of the year, access and log."""

import datetime as dt
import io
import zipfile
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.bank.models import BankAccount, BankMatch, BankTransaction
from ledgerax.books import audit_file
from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import FiscalYear, LedgerAccount
from ledgerax.books.posting import Line, post_entry
from ledgerax.books.year_end import close_year, fiscal_year
from ledgerax.core.models import AuditEvent
from ledgerax.crm.models import Contact
from ledgerax.demo.factories import CompanyFactory, MembershipFactory
from ledgerax.purchases.models import Bill
from ledgerax.readiness.accountant_pack import build_pack, open_items, trial_rows
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company, Membership

D = Decimal
YEAR = 2025
END = dt.date(2025, 12, 31)
TODAY = dt.date(2026, 3, 1)


@pytest.fixture
def sole(two_tenants):
    """Alice's eenmanszaak with a chart."""
    company: Company = CompanyFactory(  # type: ignore[assignment]
        account=two_tenants["acme"],
        name="Alice Advies",
        legal_form=Company.LegalForm.EENMANSZAAK,
    )
    MembershipFactory(company=company, user=two_tenants["alice"], role=Membership.Role.OWNER)
    ensure_chart(company)
    return company


@pytest.fixture
def fy(sole):
    return fiscal_year(sole, YEAR)


def account(company, code):
    return LedgerAccount.objects.get(company=company, code=code)


def contact(company, name="Bakker"):
    return Contact.objects.get_or_create(
        company=company, name=name, defaults={"account_id": company.account_id}
    )[0]


def post(company, day, debit, credit, amount):
    """Book an amount from one account code to another."""
    lines = [
        Line(account(company, debit), debit=D(amount)),
        Line(account(company, credit), credit=D(amount)),
    ]
    return post_entry(company, day, "Test", lines)


def invoice(company, number, total, day=dt.date(2025, 11, 1), **kw):
    kw = {"status": Invoice.Status.OPEN, **kw}
    return Invoice.objects.create(
        account_id=company.account_id,
        company=company,
        contact=contact(company),
        number=number,
        issue_date=day,
        total=D(total),
        **kw,
    )


def pay_by_bank(company, day, amount, **target):
    """A bank line linked to an invoice or bill."""
    bank, _ = BankAccount.objects.get_or_create(
        company=company,
        defaults={
            "account_id": company.account_id,
            "name": "ING",
            "ledger_account": system_account(company, "bank"),
        },
    )
    tx = BankTransaction.objects.create(
        account_id=company.account_id,
        company=company,
        bank_account=bank,
        date=day,
        amount=D(amount),
        status="matched" if target else "unmatched",
        fingerprint=f"{day}{amount}{target}",
    )
    if target:
        BankMatch.objects.create(
            account_id=company.account_id,
            transaction=tx,
            kind=next(iter(target)),
            amount=D(amount),
            **target,
        )
    return tx


def unzip(pack):
    archive = zipfile.ZipFile(io.BytesIO(pack.content))
    return {n: archive.read(n) for n in archive.namelist()}


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def names(items):
    return {i.number: i.open for i in items}


# --- Contents ----------------------------------------------------------------


def test_pack_holds_all_parts_and_the_same_audit_file(sole, fy):
    post(sole, dt.date(2025, 5, 1), "1100", "8000", 100)
    pack = build_pack(fy, TODAY)
    files = unzip(pack)
    assert pack.filename == "accountant-pack-alice-advies-2025.zip"
    assert [n.split("/")[0] for n in files] == [
        "1-audit-file",
        *["2-trial-balance"] * 2,
        *["3-open-items"] * 4,
        "4-year-end-notes",
    ]
    xaf = audit_file.build(fy, today=TODAY)
    assert files[f"1-audit-file/{xaf.filename}"] == xaf.content
    assert all(c.startswith(b"%PDF") for n, c in files.items() if n.endswith(".pdf"))
    assert "1100;" in files["2-trial-balance/trial-balance-2025.csv"].decode("utf-8-sig")


def test_a_year_without_bookings_still_gives_a_pack(fy):
    assert len(unzip(build_pack(fy, TODAY))) == 8


def test_bv_pack_has_no_private_use(two_tenants):
    bv: Company = CompanyFactory(  # type: ignore[assignment]
        account=two_tenants["acme"], legal_form=Company.LegalForm.BV
    )
    ensure_chart(bv)
    assert len(unzip(build_pack(fiscal_year(bv, YEAR), TODAY))) == 8


def test_trial_balance_opens_with_last_year_and_balances(sole, fy, two_tenants):
    post(sole, dt.date(2024, 5, 1), "1100", "8000", 100)
    post(sole, dt.date(2025, 5, 1), "4300", "1100", 30)
    post(sole, dt.date(2026, 1, 5), "4300", "1100", 7)  # next year: not in the pack
    before = trial_rows(fy)
    rows = {r.account.code: (r.opening, r.debit, r.credit, r.closing) for r in before}
    assert rows["1100"] == (D(100), D(0), D(30), D(70))
    assert rows["4300"] == (D(0), D(30), D(0), D(30))
    assert "8000" not in rows  # last year's revenue is in the capital
    assert sum(r.opening for r in before) == sum(r.closing for r in before) == 0
    close_year(fiscal_year(sole, 2024), two_tenants["alice"])
    fy = FiscalYear.objects.get(pk=fy.pk)
    close_year(fy, two_tenants["alice"])
    assert [(r.account.code, r.closing) for r in trial_rows(fy)] == [
        (r.account.code, r.closing) for r in before
    ]


# --- Open items --------------------------------------------------------------


def test_paid_after_the_year_was_still_open_on_the_last_day(sole, fy):
    pay_by_bank(sole, dt.date(2026, 1, 10), 121, invoice=invoice(sole, "A", 121, status="paid"))
    pay_by_bank(sole, dt.date(2025, 12, 31), 50, invoice=invoice(sole, "B", 50, status="paid"))
    part = invoice(sole, "C", 200)
    pay_by_bank(sole, dt.date(2025, 12, 1), 80, invoice=part)
    invoice(sole, "D", 10, day=dt.date(2026, 1, 1))
    invoice(sole, "", 10, status="draft")
    assert names(open_items(fy, TODAY).invoices) == {"A": D(121), "C": D(120)}


def test_payment_booked_by_hand(sole, fy):
    in_time = post(sole, dt.date(2025, 12, 1), "1100", "8000", 10)
    late = post(sole, dt.date(2026, 1, 3), "1100", "8000", 10)
    invoice(sole, "A", 10, status="paid", payment_entry=in_time)
    invoice(sole, "B", 10, status="paid", payment_entry=late)
    assert names(open_items(fy, TODAY).invoices) == {"B": D(10)}


def test_credit_notes(sole, fy):
    credit = {"kind": Invoice.Kind.CREDIT_NOTE}
    gone = invoice(sole, "A", 100, status="credited")
    invoice(sole, "CA1", 40, credited_invoice=gone, **credit)
    invoice(sole, "CA2", 60, credited_invoice=gone, status="paid", **credit)
    later = invoice(sole, "B", 100, status="credited")
    invoice(
        sole, "CB", 100, day=dt.date(2026, 1, 5), credited_invoice=later, status="paid", **credit
    )
    partly = invoice(sole, "C", 100)
    invoice(sole, "CC", 25, credited_invoice=partly, **credit)
    assert names(open_items(fy, TODAY).invoices) == {"B": D(100), "C": D(100), "CC": D(-25)}


def test_open_bills_and_bank_lines(sole, fy):
    bill = {
        "account_id": sole.account_id,
        "company": sole,
        "contact": contact(sole, "KPN"),
        "bill_date": dt.date(2025, 12, 5),
        "total": D(60),
    }
    paid = Bill.objects.create(supplier_reference="K1", status="paid", **bill)
    pay_by_bank(sole, dt.date(2025, 12, 20), -60, bill=paid)
    late = Bill.objects.create(supplier_reference="K2", status="paid", **bill)
    pay_by_bank(sole, dt.date(2026, 1, 20), -60, bill=late)
    Bill.objects.create(supplier_reference="K3", status="draft", **bill)
    old = pay_by_bank(sole, dt.date(2024, 12, 20), -5)
    pay_by_bank(sole, dt.date(2026, 1, 21), -6)
    items = open_items(fy, TODAY)
    assert names(items.bills) == {"K2": D(60)}
    assert items.bank_lines == [old]


def test_running_year_shows_what_is_open_today(sole, fy):
    invoice(sole, "A", 121, day=dt.date(2025, 6, 1))
    invoice(sole, "B", 121, day=dt.date(2025, 9, 1))
    items = open_items(fy, dt.date(2025, 7, 1))
    assert items.on == dt.date(2025, 7, 1)
    assert names(items.invoices) == {"A": D(121)}


# --- Access and log ----------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        (Membership.Role.OWNER, True),
        (Membership.Role.ACCOUNTANT, True),
        (Membership.Role.ACCOUNTANT_READ, True),
        (Membership.Role.MEMBER, False),
        (Membership.Role.READ_ONLY, False),
    ],
)
def test_who_may_download(client, sole, fy, two_tenants, role, allowed):
    alice = two_tenants["alice"]
    alice.account_links.update(is_admin=False)
    Membership.objects.filter(company=sole, user=alice).update(role=role)
    login(client, alice, sole)
    url = reverse("readiness:accountant_pack", args=[YEAR])
    for page in ("books:years", "attachments:archive"):
        assert (url in client.get(reverse(page)).content.decode()) is allowed
    response = client.get(url)
    assert response.status_code == (200 if allowed else 403)
    events = AuditEvent.objects.filter(action="export.accountant_pack")
    assert events.count() == int(allowed)
    if allowed:
        assert response["Content-Type"] == "application/zip"
        event = events.get()
        assert event.actor == alice
        assert "2025" in event.summary


def test_unknown_year_is_not_found(client, sole, two_tenants):
    login(client, two_tenants["alice"], sole)
    assert client.get(reverse("readiness:accountant_pack", args=[1999])).status_code == 404


def test_another_customer_gets_their_own_company(client, sole, fy, two_tenants):
    login(client, two_tenants["bob"], sole)
    response = client.get(reverse("readiness:accountant_pack", args=[YEAR]))
    assert "alice-advies" not in response.get("Content-Disposition", "")
