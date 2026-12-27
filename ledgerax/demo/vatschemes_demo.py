"""Demo data for the KOR, the ICP listing and the one-stop shop (OSS).

Two small businesses of the demo owner: an illustrator under the small
business scheme (KOR), with an EU business customer and a foreign software
bill, and a web shop in the one-stop shop that sells posters and downloads to
consumers in other EU countries.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, period_for, post_entry
from ledgerax.books.tax import default_tax_rate
from ledgerax.books.vat_return import finalise_period, mark_filed
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.demo.bank_demo import finalise_ended_quarters
from ledgerax.demo.factories import fake
from ledgerax.purchases.models import Bill, BillLine
from ledgerax.purchases.services import approve_bill
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User
from ledgerax.vatschemes import icp, oss
from ledgerax.vatschemes.models import VatScheme
from ledgerax.vatschemes.periods import add_quarters, filing_deadline, quarter_bounds, quarter_of
from ledgerax.vatschemes.rates import sales_rate_for

D = Decimal


def _contact(
    company: Company, name: str, country: str, vat_number: str = "", **kw: bool
) -> Contact:
    """Create a demo customer or supplier.

    Args:
        company: The demo company.
        name: Its name.
        country: ISO country code.
        vat_number: VAT number; empty for a consumer.
        **kw: Other fields, e.g. ``is_supplier``.

    Returns:
        The contact.
    """
    return Contact.objects.create(
        account_id=company.account_id,
        company=company,
        name=name,
        country=country,
        vat_number=vat_number,
        email=f"{fake.user_name()}@demo.ledgerax.test",
        payment_terms_days=14,
        **kw,
    )


def _sell(company: Company, contact: Contact, item: Item, day: dt.date, owner: User) -> Invoice:
    """Invoice one item and finalise the invoice.

    Args:
        company: The demo company.
        contact: The customer.
        item: What is sold.
        day: Invoice date.
        owner: The demo user.

    Returns:
        The invoice.
    """
    invoice = Invoice.objects.create(
        account_id=company.account_id, company=company, contact=contact, issue_date=day
    )
    InvoiceLine.objects.create(
        invoice=invoice,
        item=item,
        description=item.line_text,
        quantity=D(1),
        unit_price=item.sales_price or D(0),
        tax_rate=sales_rate_for(company, contact, day, item.kind),
    )
    return finalise(invoice, owner)


def _item(company: Company, name: str, kind: str, price: str) -> Item:
    """Create a product or service.

    Args:
        company: The demo company.
        name: Its name.
        kind: An ``Item.Kind`` value.
        price: Price without VAT.

    Returns:
        The item.
    """
    item = Item(company=company, name=name, kind=kind, sales_price=D(price), is_sold=True)
    item.save()
    return item


def _open_books(company: Company, day: dt.date, owner: User) -> None:
    """Book the owner's starting money.

    Args:
        company: The demo company.
        day: Booking date.
        owner: The demo user.
    """
    ensure_chart(company)
    post_entry(
        company,
        day,
        "Starting capital from the owner",
        [
            Line(system_account(company, "bank"), debit=D("2500.00")),
            Line(system_account(company, "owner_capital"), credit=D("2500.00")),
        ],
        source=JournalEntry.Source.OPENING,
        user=owner,
    )


def _spread(start: dt.date, today: dt.date, count: int) -> list[dt.date]:
    """Dates spread evenly over a period, the last one before today.

    Args:
        start: First date.
        today: Reference date.
        count: How many.

    Returns:
        The dates.
    """
    step = max((today - start).days // count, 1)
    return [min(start + dt.timedelta(days=i * step), today) for i in range(count)]


def seed_kor_company(company: Company, owner: User, today: dt.date | None = None) -> None:
    """Fill the demo company that uses the KOR.

    Args:
        company: The demo eenmanszaak.
        owner: The demo owner.
        today: Reference date (defaults to today).
    """
    today = today or dt.date.today()
    start = dt.date(today.year - 1, 1, 1)
    VatScheme.objects.create(account_id=company.account_id, company=company, kor_from=start)
    _open_books(company, start, owner)
    local = [_contact(company, f"{fake.last_name()} {w}", "NL") for w in ("Bakkerij", "Kapsalon")]
    german = _contact(company, "Verlag am Park GmbH", "DE", "DE811234567")
    work = _item(company, "Illustration", Item.Kind.SERVICE, "1350.00")
    for i, day in enumerate(_spread(start + dt.timedelta(days=20), today, 24)):
        _sell(company, local[i % 2], work, day, owner)
    cover = _item(company, "Book cover design", Item.Kind.SERVICE, "950.00")
    previous, _ = quarter_bounds(*add_quarters(*quarter_of(today), -1))
    _sell(company, german, cover, previous + dt.timedelta(days=40), owner)
    supplier = _contact(
        company, "Pixel Software Ltd", "IE", "IE6388047V", is_customer=False, is_supplier=True
    )
    bill = Bill.objects.create(
        account_id=company.account_id,
        company=company,
        contact=supplier,
        supplier_reference=f"PX-{previous:%Y%m}",
        bill_date=previous + dt.timedelta(days=12),
    )
    BillLine.objects.create(
        bill=bill,
        description="Drawing software, yearly plan",
        expense_account=LedgerAccount.objects.get(company=company, code="4310"),
        tax_rate=default_tax_rate(company, "PEU"),
        net_amount=D("264.00"),
    )
    approve_bill(bill, owner)
    if filing_deadline(quarter_bounds(*quarter_of(previous))[1]) < today:
        icp.mark_filed(company, previous, "", owner)
        mark_filed(finalise_period(period_for(company, previous), owner))


def seed_oss_company(company: Company, owner: User, today: dt.date | None = None) -> None:
    """Fill the demo web shop that sells to consumers in the EU.

    Quarters whose deadline has passed are marked filed, and one
    sale from a filed quarter was refunded since, which gives a correction.

    Args:
        company: The demo company.
        owner: The demo owner.
        today: Reference date (defaults to today).
    """
    today = today or dt.date.today()
    current = quarter_of(today)
    start, _ = quarter_bounds(*add_quarters(*current, -3))
    VatScheme.objects.create(account_id=company.account_id, company=company, oss_from=start)
    _open_books(company, start, owner)
    poster = _item(company, "Art print, framed", Item.Kind.PRODUCT, "145.00")
    course = _item(company, "Online drawing course", Item.Kind.DIGITAL, "89.00")
    consumers = [
        _contact(company, fake.name(), country) for country in ("DE", "BE", "FR", "SE", "ES", "NL")
    ]
    gallery = _contact(company, "Galerie Lumière SARL", "FR", "FR40303265045")
    first: Invoice | None = None
    for i, day in enumerate(_spread(start + dt.timedelta(days=5), today, 30)):
        invoice = _sell(company, consumers[i % 6], poster if i % 3 else course, day, owner)
        first = first or invoice
    for back in (3, 2, 1):
        opened, _ = quarter_bounds(*add_quarters(*current, -back))
        _sell(company, gallery, poster, opened + dt.timedelta(days=30), owner)
    for back in (3, 2, 1):
        year, quarter = add_quarters(*current, -back)
        opened, end = quarter_bounds(year, quarter)
        if filing_deadline(end) < today:
            oss.mark_filed(company, year, quarter, f"OSS-{year}-{quarter}", owner)
            icp.mark_filed(company, opened, "", owner)
    finalise_ended_quarters(company, owner, today)
    if first is not None:
        note = create_credit_note(first)
        note.issue_date = today
        note.save(update_fields=["issue_date"])
        finalise(note, owner)
