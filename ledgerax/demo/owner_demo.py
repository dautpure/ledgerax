"""Demo data for the owner screens of the demo eenmanszaak.

The demo account keeps the owner's former sole proprietorship. It gets a
business car, a laptop and furniture in the fixed asset register (bought and
booked), monthly car costs, private withdrawals, a log of non-client hours
that keeps the hours criterion on pace (ticked off as checked), the year's
income tax inputs, private use of the car and phone, and a plan to move the business into a BV.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, post_entry
from ledgerax.books.year_end import fiscal_year
from ledgerax.demo.factories import fake
from ledgerax.fixedassets.models import FixedAsset
from ledgerax.owner.hours import progress
from ledgerax.owner.income_tax import estimate_for
from ledgerax.owner.models import BvConversion, HoursEntry
from ledgerax.owner.private import private_use_for, record_movement
from ledgerax.readiness import services as readiness
from ledgerax.readiness.models import ReadinessMark
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal
ZERO = Decimal("0.00")


def _buy(
    company: Company,
    owner: User,
    name: str,
    code: str,
    day: dt.date,
    cost: D,
    life: int,
    *,
    residual: D = ZERO,
    kia: bool = True,
) -> None:
    """Book an asset bought from the bank and put it in the register.

    Args:
        company: The business.
        owner: Who books it.
        name: What it is.
        code: Balance sheet account code.
        day: Purchase date.
        cost: Price excluding VAT.
        life: Useful life in years.
        residual: Value left at the end of its life.
        kia: Whether it counts for the small-business investment deduction.
    """
    account = LedgerAccount.objects.get(company=company, code=code)
    post_entry(
        company,
        day,
        f"Bought {name}",
        [Line(account, debit=cost), Line(system_account(company, "bank"), credit=cost)],
        source=JournalEntry.Source.MANUAL,
        user=owner,
    )
    FixedAsset.objects.create(
        account_id=company.account_id,
        company=company,
        name=name,
        ledger_account=account,
        purchase_date=day,
        cost=cost,
        useful_life_years=life,
        residual_value=residual,
        kia_eligible=kia,
    )


def _car_costs(company: Company, owner: User, start: dt.date, today: dt.date) -> None:
    """Book monthly fuel, insurance and maintenance of the business car.

    Args:
        company: The business.
        owner: Who books it.
        start: First month.
        today: Last day to book.
    """
    day = start.replace(day=28)
    while day <= today:
        amount = D(fake.random_int(300, 480))
        post_entry(
            company,
            day,
            f"Car costs {day:%B} (fuel, insurance, maintenance)",
            [
                Line(system_account(company, "car_costs"), debit=amount),
                Line(system_account(company, "bank"), credit=amount),
            ],
            source=JournalEntry.Source.MANUAL,
            user=owner,
        )
        day = (day + dt.timedelta(days=32)).replace(day=28)


def _log_hours(company: Company, owner: User, year_start: dt.date, today: dt.date) -> int:
    """Log non-client hours so the hours criterion is just on pace.

    Timesheet hours count already; the log adds admin, acquisition, travel
    and training hours on weekdays until the year is about 5% ahead of the
    1,225-hour pace.

    Args:
        company: The business.
        owner: The entrepreneur.
        year_start: First day of the year.
        today: Reference date.

    Returns:
        The number of log entries created.
    """
    pace = progress(company, owner.pk, today.year, today=today)
    goal = pace.expected * D("1.05") - pace.total
    days = [
        year_start + dt.timedelta(days=n)
        for n in range((today - year_start).days)
        if (year_start + dt.timedelta(days=n)).weekday() < 5
    ]
    if goal <= 0 or not days:
        return 0
    per_day = goal / len(days)
    activities = list(HoursEntry.Activity.values)
    entries = 0
    carry = D(0)
    for day in days:
        carry += per_day
        if carry < D(2):
            continue
        hours = min(D(int(carry * 2)) / 2, D(8))
        carry -= hours
        HoursEntry.objects.create(
            account_id=company.account_id,
            company=company,
            user=owner,
            date=day,
            hours=hours,
            activity=fake.random_element(activities),
            description=fake.random_element(
                ["Bookkeeping", "Quote for a new client", "Network event", "Course", "Travel", ""]
            ),
        )
        entries += 1
    return entries


def seed_company_owner(
    company: Company, owner: User, target: Company | None = None, today: dt.date | None = None
) -> int:
    """Fill the owner screens of one demo eenmanszaak.

    Args:
        company: The demo eenmanszaak (its books are seeded already).
        owner: The demo owner.
        target: The BV the business is planned to move into, if any.
        today: Reference date (defaults to today).

    Returns:
        The number of hours log entries created.
    """
    today = today or dt.date.today()
    year_start = today.replace(month=1, day=1)
    start = today - dt.timedelta(days=110)
    car_day = year_start + dt.timedelta(days=9)
    _buy(
        company,
        owner,
        "Business car (Skoda Enyaq)",
        "0290",
        car_day,
        D("38000.00"),
        5,
        residual=D("8000.00"),
        kia=False,
    )
    _car_costs(company, owner, car_day, today)
    _buy(company, owner, "Laptop", "0210", start + dt.timedelta(days=5), D("2400.00"), 4)
    _buy(company, owner, "Desk and chair", "0200", start + dt.timedelta(days=12), D("1150.00"), 8)
    month = year_start.replace(day=25)
    while month < today:
        record_movement(
            company,
            date=month,
            kind="withdrawal",
            amount=D(fake.random_int(25, 40) * 100),
            via="bank",
            description=f"Private withdrawal {month:%B}",
            user=owner,
        )
        month = (month + dt.timedelta(days=32)).replace(day=25)
    record_movement(
        company,
        date=start + dt.timedelta(days=40),
        kind="deposit",
        amount=D("500.00"),
        via="cash",
        description="Cash put into the till",
        user=owner,
    )
    entries = _log_hours(company, owner, year_start, today)
    inputs = estimate_for(company, today.year)
    inputs.owner = owner
    inputs.provisional_paid = D(fake.random_int(20, 60) * 100)
    inputs.non_deductible = D("150.00")
    inputs.save()
    use = private_use_for(company, today.year)
    use.car_list_price = D("46500.00")
    use.car_zero_emission = True
    use.car_months = 12
    use.car_first_use_year = today.year
    use.phone_private_percent = D(20)
    use.save()
    # Hours checked and the overview kept, so the readiness score shows a hand-made tick.
    fy = fiscal_year(company, today.year)
    readiness.mark(fy, ReadinessMark.Item.HOURS, ReadinessMark.State.PROOF_KEPT, owner)
    if target is not None:
        BvConversion.objects.create(
            account_id=company.account_id,
            company=company,
            target=target,
            conversion_date=dt.date(today.year + 1, 1, 1),
            method=BvConversion.Method.NEUTRAL,
            intent_filed_on=today - dt.timedelta(days=30),
            notes="Demo plan: the business moves into the werk-BV from 1 January.",
        )
    return entries
