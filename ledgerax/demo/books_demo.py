"""Demo bookkeeping data: customers, suppliers, items, time, invoices, bills and expenses.

Called by :func:`ledgerax.demo.services.seed_demo` for every demo company, so a
demo account shows realistic phase 2 screens: open and overdue invoices, a
credit note, unbilled time, approved bills, expenses paid privately, and the
ledger postings and VAT quarters behind all of them. Payments come from the
demo bank statement in :mod:`ledgerax.demo.bank_demo`.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, LedgerAccount, TaxRate
from ledgerax.books.posting import Line, post_entry
from ledgerax.books.tax import default_tax_rate
from ledgerax.books.year_end import is_owner_business
from ledgerax.catalog.models import Item
from ledgerax.catalog.services import add_suggested_items
from ledgerax.crm.models import Contact, ContactPerson
from ledgerax.demo.factories import fake
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.purchases.services import approve_bill, post_expense
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise, recalculate
from ledgerax.tenancy.models import Company
from ledgerax.timesheets.models import TimeEntry
from ledgerax.timesheets.services import invoice_time
from ledgerax.users.models import User

D = Decimal

#: (name suffix, country, VAT prefix) for demo customers.
CUSTOMERS = (
    ("Logistiek B.V.", "NL", "NL"),
    ("Retail Group N.V.", "NL", "NL"),
    ("Zorggroep", "NL", ""),
    ("Software GmbH", "DE", "DE"),
    ("Consulting BVBA", "BE", "BE"),
    ("Analytics Ltd", "GB", ""),
)

#: (name, country, cost account code, VAT code, typical net amount) for demo suppliers.
SUPPLIERS = (
    ("KPN B.V.", "NL", "4320", "P21", "65.00"),
    ("Regus Nederland B.V.", "NL", "4100", "P21", "450.00"),
    ("Atlassian Pty Ltd", "IE", "4310", "PEU", "120.00"),
    ("Administratiekantoor Jansen", "NL", "4510", "P21", "275.00"),
)

#: (merchant, description, account code, VAT code, gross amount, paid from).
EXPENSES = (
    ("NS", "Train to client", "4200", "P9", "23.40", "bank"),
    ("Albert Heijn", "Coffee and lunch for workshop", "4410", "P9", "38.15", "private"),
    ("Coolblue", "Monitor", "0210", "P21", "249.00", "bank"),
    ("Shell", "Fuel", "4200", "P21", "81.70", "private"),
    ("Bol.com", "Books on Django", "4530", "P9", "54.50", "bank"),
    ("Q-Park", "Parking Utrecht", "4200", "P21", "12.50", "cash"),
)


@dataclass
class BooksCounts:
    """How many rows the demo created for one company.

    Attributes:
        contacts: Customers and suppliers.
        time_entries: Time entries.
        invoices: Invoices and credit notes.
        bills: Supplier bills.
        expenses: Expenses.
        items: Products and services.
    """

    contacts: int = 0
    time_entries: int = 0
    invoices: int = 0
    bills: int = 0
    expenses: int = 0
    items: int = 0


def _vat_id(prefix: str) -> str:
    """Make up a VAT number in the shape used by a country.

    Args:
        prefix: Country code, or empty for no VAT number.

    Returns:
        A fake VAT id, or an empty string.
    """
    if not prefix:
        return ""
    if prefix == "NL":
        return f"NL{fake.numerify('#########')}B01"
    return f"{prefix}{fake.numerify('#########')}"


def _contacts(company: Company) -> tuple[list[Contact], list[tuple[Contact, tuple]]]:
    """Create demo customers (with a contact person each) and suppliers.

    Args:
        company: The demo company.

    Returns:
        ``(customers, [(supplier, template), ...])``.
    """
    customers = []
    for suffix, country, vat in CUSTOMERS:
        c = Contact.objects.create(
            account_id=company.account_id,
            company=company,
            name=f"{fake.last_name()} {suffix}",
            country=country,
            vat_number=_vat_id(vat),
            email=f"facturen@{fake.domain_word()}.demo.ledgerax.test",
            address_line=fake.street_address() if country == "NL" else "Hauptstrasse 1",
            postal_code=fake.postcode() if country == "NL" else "10115",
            city=fake.city() if country == "NL" else "Berlin",
            payment_terms_days=fake.random_element([14, 30, 30, 45]),
            hourly_rate=D(fake.random_element(["85.00", "95.00", "110.00", "125.00"])),
        )
        ContactPerson.objects.create(
            contact=c, name=fake.name(), role="Accounts payable", email=c.email, is_primary=True
        )
        customers.append(c)
    # One customer pays at month end, one has room left, and the customer of the
    # draft invoice goes over their limit with it.
    customers[0].payment_terms_basis = Contact.TermsBasis.END_OF_MONTH
    customers[1].credit_limit = D("50000.00")
    customers[5].credit_limit = D("750.00")
    for c in (customers[0], customers[1], customers[5]):
        c.save(update_fields=["payment_terms_basis", "credit_limit"])
    suppliers = [
        (
            Contact.objects.create(
                account_id=company.account_id,
                company=company,
                name=name,
                country=country,
                vat_number=_vat_id(country),
                is_customer=False,
                is_supplier=True,
                payment_terms_days=14,
            ),
            tpl,
        )
        for tpl in SUPPLIERS
        for name, country, *_ in [tpl]
    ]
    return customers, suppliers


def _weekdays(start: dt.date, end: dt.date) -> list[dt.date]:
    """Working days between two dates, inclusive.

    Args:
        start: First day.
        end: Last day.

    Returns:
        Monday-to-Friday dates.
    """
    days = []
    day = start
    while day <= end:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def seed_company_books(company: Company, owner: User, today: dt.date | None = None) -> BooksCounts:
    """Fill one demo company's books with about four months of activity.

    Args:
        company: A company in a demo account.
        owner: The demo user who records time and posts documents.
        today: Reference date (defaults to today); activity is dated before it.

    Returns:
        Counts of what was created.
    """
    today = today or dt.date.today()
    counts = BooksCounts()
    ensure_chart(company)
    start = today - dt.timedelta(days=120)

    if is_owner_business(company):
        # An eenmanszaak has no shares: the owner's starting money is capital.
        opening = (
            "Starting capital from the owner",
            [
                Line(system_account(company, "bank"), debit=D("15000.00")),
                Line(system_account(company, "owner_capital"), credit=D("15000.00")),
            ],
        )
    else:
        opening = (
            "Share capital paid in",
            [
                Line(system_account(company, "bank"), debit=D("15000.00")),
                Line(system_account(company, "share_capital"), credit=D("100.00")),
                Line(system_account(company, "dga_current"), credit=D("14900.00")),
            ],
        )
    post_entry(
        company,
        start,
        opening[0],
        opening[1],
        source=JournalEntry.Source.OPENING,
        user=owner,
    )

    customers, suppliers = _contacts(company)
    counts.contacts = len(customers) + len(suppliers)
    counts.items = add_suggested_items(company)
    consulting = Item.objects.get(company=company, name="Consulting")
    consulting.sales_price = D("110.00")
    consulting.save(update_fields=["sales_price"])
    rates: dict[str, TaxRate] = {}

    def rate(code: str) -> TaxRate:
        """The company's tax rate for a VAT code (cached)."""
        if code not in rates:
            rates[code] = default_tax_rate(company, code)
        return rates[code]

    # Time for three customers, most of it already invoiced month by month.
    billed = [*customers[:2], customers[3]]
    for day in _weekdays(start, today - dt.timedelta(days=1)):
        for contact in fake.random_elements(billed, length=fake.random_int(0, 2), unique=True):
            TimeEntry.objects.create(
                account_id=company.account_id,
                company=company,
                user=owner,
                contact=contact,
                date=day,
                hours=D(fake.random_element(["2.00", "4.00", "6.00", "8.00", "3.50"])),
                description=fake.random_element(
                    [
                        "Architecture review",
                        "Sprint work",
                        "Workshop",
                        "Integration build",
                        "Data migration",
                        "Stakeholder meeting",
                    ]
                ),
                hourly_rate=contact.default_rate,
                billable=fake.random_int(0, 9) > 0,
            )
            counts.time_entries += 1

    month_ends = sorted(
        {dt.date(d.year, d.month, 1) - dt.timedelta(days=1) for d in _weekdays(start, today)}
        - {start - dt.timedelta(days=start.day)}
    )
    for month_end in month_ends:
        for contact in billed:
            try:
                draft = invoice_time(company, contact, until=month_end)
            except ValueError:
                continue
            draft.issue_date = month_end + dt.timedelta(days=1)
            draft.save(update_fields=["issue_date"])
            finalise(draft, owner)
            counts.invoices += 1

    # A fixed-price invoice that is overdue, and one that was credited in full.
    for contact, days_ago, price in ((customers[2], 50, "2400.00"), (customers[4], 35, "1800.00")):
        inv = Invoice.objects.create(
            account_id=company.account_id,
            company=company,
            contact=contact,
            issue_date=today - dt.timedelta(days=days_ago),
            reference=f"PO-{fake.numerify('####')}",
        )
        InvoiceLine.objects.create(
            invoice=inv,
            description="Fixed-price implementation project",
            quantity=D(1),
            unit_price=D(price),
            tax_rate=rate(contact.sales_vat_code),
        )
        inv = finalise(inv, owner)
        counts.invoices += 1
    note = create_credit_note(inv)
    note.issue_date = today - dt.timedelta(days=30)
    note.save(update_fields=["issue_date"])
    finalise(note, owner)
    counts.invoices += 1

    # One draft invoice left to finish.
    draft = Invoice.objects.create(
        account_id=company.account_id, company=company, contact=customers[5], issue_date=today
    )
    InvoiceLine.objects.create(
        invoice=draft,
        item=consulting,
        description=consulting.line_text,
        quantity=D(8),
        unit_price=D("110.00"),
        tax_rate=rate(customers[5].sales_vat_code),
    )
    recalculate(draft)
    counts.invoices += 1

    # Monthly bills from each supplier; the latest month still open.
    for month_end in month_ends:
        for supplier, (_, _, code, vat, amount) in suppliers:
            bill = Bill.objects.create(
                account_id=company.account_id,
                company=company,
                contact=supplier,
                supplier_reference=f"{supplier.name[:3].upper()}-{month_end:%Y%m}",
                bill_date=month_end - dt.timedelta(days=fake.random_int(0, 10)),
            )
            cost = LedgerAccount.objects.get(company=company, code=code)
            BillLine.objects.create(
                bill=bill,
                description=f"{cost.name} {month_end:%B}",
                expense_account=cost,
                tax_rate=rate(vat),
                net_amount=D(amount),
            )
            approve_bill(bill, owner)
            counts.bills += 1

    for i, (merchant, text, code, vat, gross, paid_from) in enumerate(EXPENSES):
        post_expense(
            Expense(
                company=company,
                user=owner,
                date=today - dt.timedelta(days=10 + i * 15),
                merchant=merchant,
                description=text,
                expense_account=LedgerAccount.objects.get(company=company, code=code),
                tax_rate=rate(vat),
                gross_amount=D(gross),
                paid_from=paid_from,
            ),
            owner,
        )
        counts.expenses += 1
    return counts
