"""Demo data for the mileage log.

* The demo eenmanszaak drives its electric business car: a log for the year
  that follows on from reading to reading, with commuting, customer visits and
  a few private trips.
* The first werk-BV reimburses the owner's private car: customer visits, with
  the allowance of the earlier months booked and the latest trips still open.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.books.year_end import is_owner_business
from ledgerax.crm.models import Contact
from ledgerax.demo.factories import fake
from ledgerax.mileage.models import Car, Trip
from ledgerax.mileage.services import book_claim
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

HOME = "Kerkstraat 12, 3581RD Utrecht"
#: Where customers sit, with the distance from home.
PLACES = (
    ("Stationsplein 45, 3013AK Rotterdam", 61),
    ("Zuidas 100, 1082MD Amsterdam", 43),
    ("High Tech Campus 5, 5656AE Eindhoven", 92),
    ("Binckhorstlaan 36, 2516BE Den Haag", 66),
)
OFFICE = "Maliebaan 50, 3581CS Utrecht"


def _log(car: Car, day: dt.date, legs: list[dict], reading: int | None) -> int | None:
    """Log the trips of one day.

    Args:
        car: The vehicle.
        day: The day.
        legs: Trip fields per leg, with ``km``.
        reading: Odometer at the start; None for a vehicle without readings.

    Returns:
        The odometer at the end.
    """
    for leg in legs:
        km = leg.pop("km")
        end = reading + km if reading is not None else None
        Trip.objects.create(
            account_id=car.account_id,
            company=car.company,
            car=car,
            driver=car.driver,
            date=day,
            distance_km=Decimal(km),
            start_odometer=reading,
            end_odometer=end,
            **leg,
        )
        reading = end
    return reading


def _visit(place: tuple[str, int], contact: Contact | None) -> list[dict]:
    """A customer visit: there and back.

    Args:
        place: Address and distance.
        contact: The customer.

    Returns:
        Two legs.
    """
    address, km = place
    text = fake.random_element(["Project meeting", "Workshop", "Quote", "Delivery"])
    base = {"kind": "business", "contact": contact, "purpose": text, "km": km}
    return [
        {**base, "from_address": HOME, "to_address": address},
        {**base, "from_address": address, "to_address": HOME},
    ]


def seed_company_mileage(company: Company, owner: User, today: dt.date | None = None) -> int:
    """Fill the mileage log of one demo company.

    An eenmanszaak gets a business car, any other company the owner's private one.

    Args:
        company: The demo company (its books are seeded already).
        owner: The driver.
        today: Reference date (defaults to today).

    Returns:
        The number of trips.
    """
    today = today or dt.date.today()
    first = today.replace(month=1, day=1)
    business = is_owner_business(company)
    car = Car.objects.create(
        account_id=company.account_id,
        company=company,
        driver=owner,
        ownership=Car.Ownership.BUSINESS if business else Car.Ownership.PRIVATE,
        description="Skoda Enyaq" if business else "Volvo V60",
        plate="K482XB" if business else "RT713L",
        used_from=first,
        start_odometer=18250 if business else None,
    )
    contacts = list(Contact.objects.filter(company=company, is_customer=True)[: len(PLACES)])
    reading = car.start_odometer
    day = first + dt.timedelta(days=4)
    week = 0
    while day <= today:
        place = week % len(PLACES)
        contact = contacts[place % len(contacts)] if contacts else None
        reading = _log(car, day, _visit(PLACES[place], contact), reading)
        if business:
            office = {"kind": "commute", "km": 4}
            next_day = day + dt.timedelta(days=1)
            if next_day <= today:
                reading = _log(
                    car,
                    next_day,
                    [
                        {**office, "from_address": HOME, "to_address": OFFICE},
                        {**office, "from_address": OFFICE, "to_address": HOME},
                    ],
                    reading,
                )
            weekend = day + dt.timedelta(days=5)
            if week % 8 == 3 and weekend <= today:
                reading = _log(car, weekend, [{"kind": "private", "km": 38}], reading)
        day += dt.timedelta(days=7)
        week += 1
    booked_until = today.replace(day=1) - dt.timedelta(days=1)
    if not business and booked_until.year == today.year and booked_until >= first:
        trips = Trip.objects.filter(car=car, date__lte=booked_until)
        if trips.exists():
            book_claim(company, owner.pk, today.year, booked_until, owner)
    return Trip.objects.filter(car=car).count()
