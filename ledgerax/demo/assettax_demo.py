"""Demo data for property and road tax: an office, a van and a leased car.

The first werk-BV of each demo group owns and uses its office (OZB
assessments of last year and this year, booked and paid), owns a van paid by
quarterly road tax bills (the past periods booked and paid, the current one
still open on the calendar) and drives a car on operational lease (no road
tax for the company).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.assettax import services
from ledgerax.assettax.models import Property, PropertyAssessment, Vehicle
from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import add_months
from ledgerax.demo.factories import fake
from ledgerax.purchases.services import approve_bill, pay_bill
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal


def _book_and_pay(bill: object, paid_on: dt.date, owner: User) -> None:
    """Approve a draft bill and mark it paid; skip quietly if the period is locked.

    Args:
        bill: The draft bill.
        paid_on: Payment date.
        owner: Who approves it.
    """
    try:
        approve_bill(bill, owner)  # type: ignore[arg-type]
        pay_bill(bill, paid_on, owner)  # type: ignore[arg-type]
    except PostingError:
        pass


def seed_company_assettax(company: Company, owner: User, today: dt.date | None = None) -> int:
    """Create the property and vehicle registers of one demo company.

    Args:
        company: The company (needs a chart of accounts).
        owner: The demo owner, who books the bills.
        today: Reference date (defaults to today).

    Returns:
        The number of draft bills made.
    """
    today = today or dt.date.today()
    bills = 0
    city = fake.city()
    office = Property.objects.create(
        account_id=company.account_id,
        company=company,
        name=f"Office {city}",
        address=fake.street_address(),
        postal_code=fake.postcode(),
        municipality=city,
        owned_from=dt.date(today.year - 6, 3, 1),
        notes="Demo: owned and used by the company.",
    )
    woz = D(fake.random_int(38, 72) * 10000)
    for year in (today.year - 1, today.year):
        dated = dt.date(year, 2, 27)
        if dated > today:
            continue
        ozb = (woz * D("0.0042")).quantize(D("0.01"))
        a = PropertyAssessment.objects.create(
            account_id=company.account_id,
            estate=office,
            year=year,
            assessment_date=dated,
            reference=f"{fake.random_int(100000, 999999)}-{year}",
            woz_value=woz,
            ozb_amount=ozb,
            other_amount=D("286.40"),
        )
        bill = services.book_assessment(a, owner)
        bills += 1
        paid_on = dated + dt.timedelta(days=fake.random_int(14, 40))
        if paid_on < today:
            _book_and_pay(bill, paid_on, owner)
        woz = (woz * D("1.06")).quantize(D(1000))
    van = Vehicle.objects.create(
        account_id=company.account_id,
        company=company,
        plate=f"V{fake.random_int(100, 999)}"
        f"{fake.random_uppercase_letter()}{fake.random_uppercase_letter()}",
        description="Volkswagen Transporter",
        kind=Vehicle.Kind.VAN,
        periods_start=dt.date(today.year - 2, fake.random_int(1, 12), fake.random_int(1, 28)),
        quarterly_amount=D("87.00"),
    )
    current = van.period_containing(today)
    for start, _ in van.periods(add_months(today, -12), today):
        bill = services.book_road_tax(van, start, owner)
        bills += 1
        if current is None or start != current[0]:
            _book_and_pay(bill, start + dt.timedelta(days=fake.random_int(5, 20)), owner)
    Vehicle.objects.create(
        account_id=company.account_id,
        company=company,
        plate=f"{fake.random_uppercase_letter()}{fake.random_int(100, 999)}"
        f"{fake.random_uppercase_letter()}{fake.random_uppercase_letter()}",
        description="Skoda Enyaq (lease)",
        holding=Vehicle.Holding.OPERATIONAL_LEASE,
        periods_start=add_months(today, -14),
        notes="Demo: operational lease, the lease company pays the road tax.",
    )
    return bills
