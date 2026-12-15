"""Demo data for the owner screens of the demo eenmanszaak.

The demo account keeps the owner's former sole proprietorship. It gets a
laptop and furniture in the fixed asset register (bought and booked), a few
months of private withdrawals, a log of non-client hours next to the
timesheets, the year's income tax inputs and the private share of the phone.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, post_entry
from ledgerax.demo.factories import fake
from ledgerax.fixedassets.models import FixedAsset
from ledgerax.owner.income_tax import estimate_for
from ledgerax.owner.models import HoursEntry
from ledgerax.owner.private import private_use_for, record_movement
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal


def _buy(
    company: Company, owner: User, name: str, code: str, day: dt.date, cost: D, life: int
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
    )


def seed_company_owner(company: Company, owner: User, today: dt.date | None = None) -> int:
    """Fill the owner screens of one demo eenmanszaak.

    Args:
        company: The demo eenmanszaak (its books are seeded already).
        owner: The demo owner.
        today: Reference date (defaults to today).

    Returns:
        The number of hours log entries created.
    """
    today = today or dt.date.today()
    start = today - dt.timedelta(days=110)
    _buy(company, owner, "Laptop", "0210", start + dt.timedelta(days=5), D("2400.00"), 4)
    _buy(company, owner, "Desk and chair", "0200", start + dt.timedelta(days=12), D("1150.00"), 8)
    month = start.replace(day=25)
    while month < today:
        if month >= start:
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
    entries = 0
    day = start
    activities = list(HoursEntry.Activity.values)
    while day < today:
        if day.weekday() < 5 and fake.random_int(0, 2) == 0:
            HoursEntry.objects.create(
                account_id=company.account_id,
                company=company,
                user=owner,
                date=day,
                hours=D(fake.random_int(2, 8)) / 2,
                activity=fake.random_element(activities),
                description=fake.random_element(
                    ["Bookkeeping", "Quote for a new client", "Network event", "Course", ""]
                ),
            )
            entries += 1
        day += dt.timedelta(days=1)
    inputs = estimate_for(company, today.year)
    inputs.owner = owner
    inputs.provisional_paid = D(fake.random_int(20, 60) * 100)
    inputs.non_deductible = D("150.00")
    inputs.save()
    use = private_use_for(company, today.year)
    use.phone_private_percent = D(20)
    use.save()
    return entries
