"""Year-end readiness: the five points and their edge cases, marks, closing, screens."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ledgerax.attachments import services as attachments
from ledgerax.bank.models import BankAccount, BankTransaction
from ledgerax.books import vat_correction
from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import FiscalYear, LedgerAccount, VatCorrection, VatPeriod
from ledgerax.books.posting import Line, period_for, post_entry
from ledgerax.books.year_end import fiscal_year
from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.crm.models import Contact
from ledgerax.demo.factories import CompanyFactory, MembershipFactory
from ledgerax.owner.models import BvConversion, HoursEntry, IncomeTaxYear
from ledgerax.owner.private import book_private_use, private_use_for
from ledgerax.purchases.models import Bill, Expense
from ledgerax.readiness.models import ReadinessMark
from ledgerax.readiness.services import check_year, mark
from ledgerax.tenancy.models import Company, Membership

D = Decimal
ITEM, STATE = ReadinessMark.Item, ReadinessMark.State
YEAR = 2025
DAY = dt.date(2025, 5, 10)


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


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def item(fy, code):
    return next(i for i in check_year(fy).items if i.code == code)


def bank_line(company, status, day=DAY, n=1):
    account, _ = BankAccount.objects.get_or_create(
        company=company,
        defaults={
            "account_id": company.account_id,
            "name": "ING",
            "ledger_account": system_account(company, "bank"),
        },
    )
    for i in range(n):
        BankTransaction.objects.create(
            account_id=company.account_id,
            company=company,
            bank_account=account,
            date=day,
            amount=D(10),
            status=status,
            fingerprint=f"{status}-{day}-{i}",
        )


def book(company, day=DAY):
    return post_entry(
        company,
        day,
        "Sale",
        [
            Line(system_account(company, "bank"), debit=D(100)),
            Line(LedgerAccount.objects.get(company=company, code="8020"), credit=D(100)),
        ],
    )


def bill(company, status=Bill.Status.OPEN, day=DAY, ref="F1"):
    supplier, _ = Contact.objects.get_or_create(
        company=company, name="Hostnet", defaults={"account_id": company.account_id}
    )
    return Bill.objects.create(
        account_id=company.account_id,
        company=company,
        contact=supplier,
        supplier_reference=ref,
        bill_date=day,
        status=status,
    )


def expense(company, day=DAY, **kw):
    return Expense.objects.create(
        account_id=company.account_id,
        company=company,
        date=day,
        merchant="Shop",
        description="Paper",
        expense_account=LedgerAccount.objects.get(company=company, code="4300"),
        gross_amount=D("12.10"),
        **kw,
    )


def attach(obj):
    file = SimpleUploadedFile("bon.pdf", b"%PDF-1.4 " + str(obj.pk).encode())
    return attachments.add(obj, [file], None)[0]


def hours(company, user, total):
    for n in range(int(total / 10)):
        HoursEntry.objects.create(
            account_id=company.account_id,
            company=company,
            user=user,
            date=dt.date(YEAR, 1, 1) + dt.timedelta(days=n),
            hours=D(10),
        )


# --- The score ---------------------------------------------------------------


def test_owner_business_has_five_points_others_three(fy, books):
    assert [i.code for i in check_year(fy).items] == [
        "bank",
        "proof",
        "vat",
        "private_use",
        "hours",
    ]
    bv = check_year(fiscal_year(books["company"], YEAR))
    assert [i.code for i in bv.items] == ["bank", "proof", "vat"]
    assert (bv.ready, bv.total, bv.percent, bv.is_complete) == (3, 3, 100, True)


def test_empty_year_is_open_only_where_a_person_must_answer(fy):
    check = check_year(fy)
    assert (check.ready, check.total) == (3, 5)
    assert [i.code for i in check.warnings] == ["private_use", "hours"]


# 1. Bank ---------------------------------------------------------------------


def test_bank_counts_unmatched_and_partial_lines_of_this_year_only(fy, sole):
    status = BankTransaction.Status
    bank_line(sole, status.MATCHED, n=2)
    assert item(fy, "bank").ready
    bank_line(sole, status.UNMATCHED, day=dt.date(2024, 12, 31))
    bank_line(sole, status.UNMATCHED, day=dt.date(2026, 1, 1))
    assert item(fy, "bank").ready
    bank_line(sole, status.UNMATCHED, day=fy.start, n=2)
    bank_line(sole, status.PARTIAL, day=fy.end)
    found = item(fy, "bank")
    assert (found.ready, found.count) == (False, 3)
    assert "3 bank lines are" in found.detail
    assert f"from={fy.start}" in found.url


def test_postings_without_any_statement_are_not_ready(fy, sole):
    book(sole)
    found = item(fy, "bank")
    assert not found.ready
    assert found.url == reverse("bank:upload")


# 2. Proof --------------------------------------------------------------------


def test_missing_proof_counts_booked_bills_and_expenses(fy, sole):
    first, exp = bill(sole), expense(sole)
    bill(sole, status=Bill.Status.DRAFT, ref="draft")
    bill(sole, day=dt.date(2024, 1, 1), ref="last year")
    expense(sole, reversal_entry=book(sole))
    found = item(fy, "proof")
    assert (found.ready, found.count) == (False, 2)
    assert found.detail == "1 bill and 1 expense without a receipt or invoice."
    attach(first)
    assert item(fy, "proof").detail == "1 expense without a receipt or invoice."
    attach(exp)
    assert item(fy, "proof").ready


def test_a_removed_attachment_is_no_proof(fy, sole):
    att = attach(bill(sole))
    assert item(fy, "proof").ready
    attachments.remove(att, None)
    assert not item(fy, "proof").ready


# 3. VAT corrections ----------------------------------------------------------


def _late_vat(company, amount):
    """File Q1, then post VAT dated in it."""
    period = period_for(company, dt.date(YEAR, 2, 1))
    period.status = VatPeriod.Status.FILED
    period.save()
    post_entry(
        company,
        dt.date(YEAR, 2, 1),
        "Forgotten invoice",
        [
            Line(system_account(company, "bank"), debit=amount),
            Line(system_account(company, "vat_high"), credit=amount, vat_code="S21"),
        ],
    )
    return period


def test_suppletie_that_is_waiting(fy, sole):
    period = _late_vat(sole, D(1500))
    found = item(fy, "vat")
    assert (found.ready, found.count) == (False, 1)
    assert str(period) in found.detail
    # The error is in 2025, so 2026 is not affected.
    assert item(fiscal_year(sole, 2026), "vat").ready
    vat_correction.choose_route(period, VatCorrection.Route.SUPPLETIE, None)
    assert not item(fy, "vat").ready  # chosen, not filed yet


def test_small_correction_needs_nothing(fy, sole):
    _late_vat(sole, D(900))
    assert item(fy, "vat").ready


# 4. Private use --------------------------------------------------------------


def test_private_use_booked_or_not_applicable(fy, sole, two_tenants):
    row = private_use_for(sole, YEAR)
    assert not item(fy, "private_use").ready  # only typed in, not booked
    mark(fy, ITEM.PRIVATE_USE, STATE.NOT_APPLICABLE, two_tenants["alice"])
    assert item(fy, "private_use").mark is not None
    assert item(fy, "private_use").ready
    assert not item(fiscal_year(sole, 2026), "private_use").ready
    row.other_private_use = D(50)
    row.save()
    book_private_use(row)
    found = item(fy, "private_use")
    assert found.ready
    assert found.mark is None  # the booking counts, not the old mark
    assert found.can_mark == ()


# 5. Hours --------------------------------------------------------------------


def test_enough_hours_still_need_the_proof(fy, sole, two_tenants):
    alice = two_tenants["alice"]
    hours(sole, alice, 1230)
    found = item(fy, "hours")
    assert not found.ready
    assert "1,230 of 1,225 hours: enough" in found.detail
    mark(fy, ITEM.HOURS, STATE.PROOF_KEPT, alice)
    assert item(fy, "hours").ready


def test_proof_no_longer_counts_when_the_hours_change(fy, sole, two_tenants):
    alice = two_tenants["alice"]
    hours(sole, alice, 100)
    assert "1,125 short" in item(fy, "hours").detail
    mark(fy, ITEM.HOURS, STATE.PROOF_KEPT, alice)
    HoursEntry.objects.filter(company=sole, date=dt.date(YEAR, 1, 1)).delete()
    found = item(fy, "hours")
    assert not found.ready
    assert "changed after" in found.detail


def test_not_claiming_the_deduction_is_fine_whatever_the_hours(fy, sole, two_tenants):
    alice = two_tenants["alice"]
    mark(fy, ITEM.HOURS, STATE.NOT_APPLICABLE, alice)
    hours(sole, alice, 50)
    assert item(fy, "hours").ready


def test_job_next_to_the_business(fy, sole, two_tenants):
    hours(sole, two_tenants["alice"], 1230)
    IncomeTaxYear.objects.create(
        account_id=sole.account_id,
        company=sole,
        year=YEAR,
        owner=two_tenants["alice"],
        job_hours=D(1500),
    )
    assert "not more than half" in item(fy, "hours").detail


# --- Marks -------------------------------------------------------------------


def test_marks_that_are_refused(fy, books):
    for wrong in [("bank", STATE.PROOF_KEPT), (ITEM.PRIVATE_USE, STATE.PROOF_KEPT)]:
        with pytest.raises(ValueError, match="by hand"):
            mark(fy, *wrong, None)
    with pytest.raises(ValueError, match="by hand"):
        mark(fiscal_year(books["company"], YEAR), ITEM.HOURS, STATE.PROOF_KEPT, None)
    fy.status = FiscalYear.Status.CLOSED
    with pytest.raises(ValueError, match="closed"):
        mark(fy, ITEM.HOURS, STATE.PROOF_KEPT, None)


def test_marks_are_tenant_isolated(fy, two_tenants):
    mark(fy, ITEM.HOURS, STATE.PROOF_KEPT, None)
    with tenant_context(two_tenants["beta"].pk):
        assert not ReadinessMark.objects.exists()
    with tenant_context(two_tenants["acme"].pk):
        assert ReadinessMark.objects.count() == 1


# --- Closing -----------------------------------------------------------------


def test_closing_with_open_points_needs_the_box(client, fy, sole, two_tenants):
    login(client, two_tenants["alice"], sole)
    page = client.get(reverse("books:year", args=[YEAR])).content.decode()
    assert "3 / 5 ready" in page
    assert "I know these points are open" in page
    url = reverse("books:year_close", args=[YEAR])
    seen = check_year(fy).fingerprint

    client.post(url, {"seen": seen})
    fy.refresh_from_db()
    assert not fy.is_closed

    expense(sole)  # something changes after the page was shown
    client.post(url, {"seen": seen, "accept": "1"})
    fy.refresh_from_db()
    assert not fy.is_closed

    client.post(url, {"seen": check_year(fy).fingerprint, "accept": "1"})
    fy.refresh_from_db()
    assert fy.is_closed
    event = AuditEvent.objects.get(action="year.close_with_open_points")
    assert "2 of 5" in event.summary
    assert set(event.changes) == {
        "Receipts and invoices attached",
        "Private use corrected",
        "Hours criterion proof",
    }


def test_closing_a_complete_year_asks_nothing(client, fy, sole, two_tenants):
    mark(fy, ITEM.PRIVATE_USE, STATE.NOT_APPLICABLE, None)
    mark(fy, ITEM.HOURS, STATE.NOT_APPLICABLE, None)
    login(client, two_tenants["alice"], sole)
    page = client.get(reverse("books:year", args=[YEAR])).content.decode()
    assert "5 / 5 ready" in page
    assert "I know these points" not in page
    client.post(reverse("books:year_close", args=[YEAR]))
    fy.refresh_from_db()
    assert fy.is_closed
    assert not AuditEvent.objects.filter(action="year.close_with_open_points").exists()


# --- Screens -----------------------------------------------------------------


def test_mark_and_undo_on_screen(client, fy, sole, two_tenants):
    login(client, two_tenants["alice"], sole)
    url = reverse("readiness:mark", args=[YEAR])
    r = client.post(url, {"item": "private_use", "state": "na"})
    assert r.url == reverse("books:year", args=[YEAR])
    assert ReadinessMark.objects.get().marked_by == two_tenants["alice"]
    r = client.post(url, {"item": "private_use", "state": "", "back": "move"})
    assert r.url == reverse("owner:conversion")
    assert not ReadinessMark.objects.exists()
    client.post(url, {"item": "bank", "state": "proof"})
    assert not ReadinessMark.objects.exists()


def test_readers_see_the_score_without_buttons(client, fy, sole, two_tenants):
    MembershipFactory(company=sole, user=two_tenants["bob"], role=Membership.Role.READ_ONLY)
    login(client, two_tenants["bob"], sole)
    page = client.get(reverse("books:year", args=[YEAR])).content.decode()
    assert "3 / 5 ready" in page
    assert "No private use</button>" not in page
    assert client.post(reverse("readiness:mark", args=[YEAR]), {}).status_code == 403


def test_missing_proof_page(client, fy, sole, two_tenants):
    login(client, two_tenants["alice"], sole)
    url = reverse("readiness:missing_proof", args=[YEAR])
    assert "Nothing is missing" in client.get(url).content.decode()
    b, e = bill(sole), expense(sole)
    page = client.get(url).content.decode()
    assert reverse("purchases:bill_detail", args=[b.pk]) in page
    assert reverse("purchases:expense_detail", args=[e.pk]) in page


def test_move_to_bv_shows_the_year_before_the_move(client, sole, two_tenants):
    login(client, two_tenants["alice"], sole)
    BvConversion.objects.create(
        account_id=sole.account_id, company=sole, conversion_date=dt.date(2025, 1, 1)
    )
    page = client.get(reverse("owner:conversion")).content.decode()
    assert "Is 2024 complete?" in page
    assert "/ 5 ready" in page
    assert not FiscalYear.objects.filter(company=sole).exists()  # looking saves nothing
