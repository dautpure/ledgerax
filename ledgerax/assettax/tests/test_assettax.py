"""Property and vehicle taxes: deadlines, draft bills, screens and isolation."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.assettax import services
from ledgerax.assettax.models import Property, PropertyAssessment, Vehicle
from ledgerax.books.models import LedgerAccount
from ledgerax.compliance.calendar import sync_calendar
from ledgerax.compliance.models import ComplianceTask
from ledgerax.core.rls import tenant_context
from ledgerax.purchases.models import Bill
from ledgerax.purchases.services import approve_bill, pay_bill
from ledgerax.tenancy.models import Company

D = Decimal


@pytest.fixture(autouse=True)
def _old_companies(books):
    """Companies were added long ago, so the calendar covers the dates used here."""
    Company.objects.update(created_at=dt.datetime(2020, 1, 1, tzinfo=dt.UTC))
    books["company"].refresh_from_db()


@pytest.fixture
def office(books):
    """An office in Utrecht owned and used by Acme Ops since 2020."""
    company = books["company"]
    return Property.objects.create(
        account_id=company.account_id,
        company=company,
        name="Office Utrecht",
        address="Oudegracht 1",
        municipality="Utrecht",
        owned_from=dt.date(2020, 5, 1),
    )


@pytest.fixture
def car(books):
    """A company car with road tax periods from 15 February, paid by quarterly bill."""
    company = books["company"]
    return Vehicle.objects.create(
        account_id=company.account_id,
        company=company,
        plate="ab-123-c",
        description="Skoda Enyaq",
        periods_start=dt.date(2024, 2, 15),
        quarterly_amount=D("101.00"),
    )


@pytest.fixture
def owner(client, books):
    """Alice signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def _assessment(prop, year=2026, **kw):
    """Save an assessment dated 28 February."""
    values = {
        "assessment_date": dt.date(year, 2, 28),
        "reference": f"A{year}-001",
        "woz_value": D("450000"),
        "ozb_amount": D("1980.50"),
        "other_amount": D("312.00"),
    }
    values.update(kw)
    return PropertyAssessment.objects.create(
        account_id=prop.account_id, estate=prop, year=year, **values
    )


def _tasks(company, prefix):
    """Saved calendar tasks whose key starts with ``prefix``, by key."""
    return {
        t.key: t for t in ComplianceTask.objects.filter(company=company, key__startswith=prefix)
    }


def test_plate_and_periods(car):
    assert car.plate == "AB123C"
    starts = [s for s, _ in car.periods(dt.date(2026, 1, 1), dt.date(2026, 12, 31))]
    assert starts == [dt.date(2026, m, 15) for m in (2, 5, 8, 11)]
    assert car.period_containing(dt.date(2026, 4, 1)) == (
        dt.date(2026, 2, 15),
        dt.date(2026, 5, 14),
    )
    car.payment = Vehicle.Payment.MONTHLY
    assert car.monthly_amount == D(34) and car.period_amount == D("102.00")
    car.disposed_on = dt.date(2026, 6, 1)
    assert [s for s, _ in car.periods(dt.date(2026, 1, 1), dt.date(2026, 12, 31))] == [
        dt.date(2026, 2, 15),
        dt.date(2026, 5, 15),
    ]


def test_assessment_dates(office):
    a = _assessment(office)
    assert a.total == D("2292.50")
    assert a.objection_deadline == dt.date(2026, 4, 11)  # 6 weeks
    assert a.payment_due == dt.date(2026, 4, 28)  # 2 months after the date
    office.pays_in_instalments, office.instalments = True, 10
    assert a.payment_due == dt.date(2026, 12, 28)


def test_held_on_1_january(office):
    assert office.held_on_1_january(2021) and not office.held_on_1_january(2020)
    office.owned_until = dt.date(2026, 3, 1)
    assert office.held_on_1_january(2026) and not office.held_on_1_january(2027)


def test_calendar_ozb(books, office):
    company = books["company"]
    today = dt.date(2026, 2, 1)
    sync_calendar(company, today)
    tasks = _tasks(company, f"ozb-{office.pk}-")
    assert set(tasks) == {f"ozb-{office.pk}-2026"}
    enter = tasks[f"ozb-{office.pk}-2026"]
    assert enter.kind == "ozb" and enter.due_date == dt.date(2026, 3, 31) and enter.is_open

    a = _assessment(office)
    sync_calendar(company, today)
    tasks = _tasks(company, f"ozb-{office.pk}-")
    assert tasks[f"ozb-{office.pk}-2026"].status == "done"
    assert tasks[f"ozb-{office.pk}-2026-woz"].due_date == dt.date(2026, 4, 11)
    pay = tasks[f"ozb-{office.pk}-2026-pay"]
    assert pay.due_date == dt.date(2026, 4, 28) and pay.is_open

    a.objection_filed = True
    a.save()
    sync_calendar(company, today)
    woz = f"ozb-{office.pk}-2026-woz"
    assert _tasks(company, woz)[woz].status == "done"


def test_book_assessment_and_pay_ticks_off(books, office):
    company = books["company"]
    a = _assessment(office)
    bill = services.book_assessment(a)
    assert bill.is_draft and bill.total == D("2292.50") and bill.vat_total == 0
    assert bill.contact.name == "Gemeente Utrecht" and bill.contact.is_supplier
    assert bill.due_date == dt.date(2026, 4, 28)
    accounts = {ln.expense_account.code for ln in bill.lines.select_related("expense_account")}
    assert accounts == {"4110"}
    assert LedgerAccount.objects.get(company=company, system_key="property_tax").code == "4110"
    office.refresh_from_db()
    assert office.collector == bill.contact
    with pytest.raises(services.PostingError):
        services.book_assessment(a)
    approve_bill(bill)
    pay_bill(bill, dt.date(2026, 3, 20))
    sync_calendar(company, dt.date(2026, 3, 1))
    pay = ComplianceTask.objects.get(company=company, key=f"ozb-{office.pk}-2026-pay")
    assert pay.status == "done" and pay.done_on == dt.date(2026, 3, 20)


def test_calendar_and_booking_road_tax(books, car):
    company = books["company"]
    sync_calendar(company, dt.date(2026, 3, 1))
    tasks = _tasks(company, f"mrb-{car.pk}-")
    assert f"mrb-{car.pk}-20260515" in tasks
    task = tasks[f"mrb-{car.pk}-20260515"]
    assert task.kind == "mrb" and task.due_date == dt.date(2026, 6, 14)

    bill = services.book_road_tax(car, dt.date(2026, 5, 15))
    assert bill.supplier_reference == "MRB AB123C 2026-05-15"
    assert bill.contact.name == "Belastingdienst" and bill.total == D("101.00")
    assert bill.lines.get().expense_account.code == "4210"
    with pytest.raises(services.PostingError):
        services.book_road_tax(car, dt.date(2026, 5, 15))
    with pytest.raises(services.PostingError):
        services.book_road_tax(car, dt.date(2026, 5, 16))
    approve_bill(bill)
    pay_bill(bill, dt.date(2026, 5, 20))
    sync_calendar(company, dt.date(2026, 3, 1))
    assert ComplianceTask.objects.get(company=company, key=task.key).status == "done"


def test_no_road_tax_reminders_for_lease_or_direct_debit(books, car):
    company = books["company"]
    car.holding = Vehicle.Holding.OPERATIONAL_LEASE
    car.save()
    sync_calendar(company, dt.date(2026, 3, 1))
    assert not _tasks(company, "mrb-")
    with pytest.raises(services.PostingError):
        services.book_road_tax(car, dt.date(2026, 5, 15))
    car.holding, car.payment = Vehicle.Holding.OWNED, Vehicle.Payment.MONTHLY
    car.save()
    sync_calendar(company, dt.date(2026, 3, 1))
    assert not _tasks(company, "mrb-")
    assert services.book_road_tax(car, dt.date(2026, 5, 15)).total == D("102.00")


def test_screens(owner, books, office, car):
    company = books["company"]
    a = _assessment(office, year=dt.date.today().year)
    for url in (
        reverse("assettax:index"),
        reverse("assettax:property", args=[office.pk]),
        reverse("assettax:property_edit", args=[office.pk]),
        reverse("assettax:property_create"),
        reverse("assettax:assessment_create", args=[office.pk]),
        reverse("assettax:assessment", args=[a.pk]),
        reverse("assettax:vehicle", args=[car.pk]),
        reverse("assettax:vehicle_edit", args=[car.pk]),
        reverse("assettax:vehicle_create"),
    ):
        assert owner.get(url).status_code == 200, url
    resp = owner.post(
        reverse("assettax:vehicle_create"),
        {
            "plate": "v-456-xx",
            "kind": "van",
            "holding": "owned",
            "periods_start": "2026-01-10",
            "payment": "quarterly",
            "quarterly_amount": "55.00",
        },
    )
    assert resp.status_code == 302
    van = Vehicle.objects.get(company=company, plate="V456XX")
    assert ComplianceTask.objects.filter(company=company, key__startswith=f"mrb-{van.pk}-").exists()
    resp = owner.post(reverse("assettax:assessment_book", args=[a.pk]))
    a.refresh_from_db()
    assert resp.status_code == 302
    assert resp.url == reverse("purchases:bill_detail", args=[a.bill_id])
    resp = owner.post(reverse("assettax:vehicle_book", args=[van.pk]), {"start": "2026-04-10"})
    assert Bill.objects.filter(company=company, supplier_reference="MRB V456XX 2026-04-10").exists()
    # A second assessment for the same year is refused.
    resp = owner.post(
        reverse("assettax:assessment_create", args=[office.pk]),
        {
            "year": a.year,
            "assessment_date": f"{a.year}-02-27",
            "woz_value": "1",
            "ozb_amount": "1",
            "other_amount": "0",
        },
    )
    assert resp.status_code == 200 and "already entered" in resp.content.decode()


def test_approved_assessment_is_locked(owner, office):
    a = _assessment(office)
    approve_bill(services.book_assessment(a))
    url = reverse("assettax:assessment", args=[a.pk])
    owner.post(
        url,
        {
            "year": 2026,
            "assessment_date": "2026-02-28",
            "woz_value": "1",
            "ozb_amount": "1",
            "other_amount": "0",
            "objection_filed": "on",
        },
    )
    a.refresh_from_db()
    assert a.ozb_amount == D("1980.50") and a.objection_filed
    owner.post(url, {"delete": "1"})
    assert PropertyAssessment.objects.filter(pk=a.pk).exists()


def test_other_accounts_see_nothing(books, office, car):
    _assessment(office)
    with tenant_context(books["beta"].pk):
        assert not Property.objects.exists()
        assert not PropertyAssessment.objects.exists()
        assert not Vehicle.objects.exists()
    with tenant_context(books["acme"].pk):
        assert Property.objects.count() == 1 and Vehicle.objects.count() == 1
