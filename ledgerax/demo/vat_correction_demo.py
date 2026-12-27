"""Demo data for the Suppletie helper: an invoice found after its quarter was filed."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.books.models import VatPeriod
from ledgerax.books.vat_return import mark_filed
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.demo.vatschemes_demo import _item, _sell
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

#: Price of the forgotten job: 21% of it is just above the EUR 1,000 limit.
FORGOTTEN_PRICE = Decimal("5200.00")


def seed_vat_correction(company: Company, owner: User) -> bool:
    """File the company's finalised quarters and add an invoice that was forgotten in the last one.

    Its VAT is above EUR 1,000, so the Suppletie helper asks for a suppletie.

    Args:
        company: A demo company outside a VAT unity, with final VAT quarters.
        owner: The demo owner.

    Returns:
        True if the forgotten invoice was added.
    """
    final = list(
        VatPeriod.objects.filter(company=company, status=VatPeriod.Status.LOCKED).order_by(
            "year", "quarter"
        )
    )
    for period in final:
        mark_filed(period, f"BTW-{period.year}-{period.quarter}", owner)
    contact = Contact.objects.filter(company=company, is_customer=True, country="NL").first()
    if not final or contact is None:
        return False
    job = _item(company, "Website relaunch", Item.Kind.SERVICE, str(FORGOTTEN_PRICE))
    _sell(company, contact, job, final[-1].end - dt.timedelta(days=9), owner)
    return True
