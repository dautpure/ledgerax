"""KOR, ICP and OSS bookings in the XAF audit file."""

import datetime as dt
from decimal import Decimal

import pytest
from lxml import etree

from ledgerax.books import year_end
from ledgerax.books.audit_file import build
from ledgerax.books.tests.test_audit_file import NS, SCHEMA
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise
from ledgerax.vatschemes.models import VatScheme
from ledgerax.vatschemes.rates import sales_rate_for
from ledgerax.vatschemes.tests.test_kor import _bill

D = Decimal
DAY = dt.date(2026, 5, 4)


def _sell(company, contact, kind=Item.Kind.PRODUCT):
    """Finalise an invoice of € 100 at the rate Ledgerax picks."""
    inv = Invoice.objects.create(
        account=company.account, company=company, contact=contact, issue_date=DAY
    )
    InvoiceLine.objects.create(
        invoice=inv,
        description="Sale",
        quantity=D(1),
        unit_price=D(100),
        tax_rate=sales_rate_for(company, contact, DAY, kind),
    )
    return finalise(inv)


def _file(company):
    """The valid audit file of 2026, with its VAT parts as (account, code, %, amount, D/C)."""
    doc = etree.fromstring(build(year_end.fiscal_year(company, 2026)).content)
    SCHEMA.assertValid(doc)
    parts = [
        (
            line.findtext("x:accID", namespaces=NS),
            vat.findtext("x:vatID", namespaces=NS),
            D(vat.findtext("x:vatPerc", namespaces=NS)),
            D(vat.findtext("x:vatAmnt", namespaces=NS)),
            vat.findtext("x:vatAmntTp", namespaces=NS),
        )
        for line in doc.iterfind(".//x:trLine", NS)
        for vat in line.iterfind("x:vat", NS)
    ]
    return doc, parts


def _contact(company, **kwargs):
    """A contact of the company."""
    return Contact.objects.create(account=company.account, company=company, **kwargs)


def test_oss_and_icp_sales_in_the_audit_file(books):
    company = books["company"]
    VatScheme.objects.create(
        account_id=company.account_id, company=company, oss_from=dt.date(2026, 4, 1)
    )
    sale = _sell(company, _contact(company, name="Hans", country="DE"))
    gmbh = _contact(company, name="GmbH", country="DE", vat_number="DE136695976")
    _sell(company, gmbh)
    finalise(create_credit_note(sale))
    doc, parts = _file(company)
    # The German VAT sits on the turnover line, never on its own account 1525.
    assert [p[1:] for p in parts] == [
        ("SOG", D(19), D(19), "C"),
        ("SEG", D(0), D(0), "C"),
        ("SOG", D(19), D(19), "D"),
    ]
    assert all(p[0].startswith("8") for p in parts)
    accounts = {
        node.findtext("x:vatID", namespaces=NS): node.findtext("x:vatToPayAccID", namespaces=NS)
        for node in doc.iterfind(".//x:vatCode", NS)
    }
    assert accounts["SOS"] == accounts["SOG"] == "1525"
    assert accounts["SEG"] is accounts["SNE"] is accounts["SKR"] is None


@pytest.mark.parametrize(
    ("code", "expected"),
    [("P21", ("P21", D(0), D(0), "D")), ("PEU", ("PEU", D(21), D(21), "C"))],
)
def test_kor_books_in_the_audit_file(books, code, expected):
    """No VAT on sales; VAT on costs isn't claimed, reverse-charged VAT is owed only."""
    company = books["company"]
    VatScheme.objects.create(
        account_id=company.account_id, company=company, kor_from=dt.date(2026, 1, 1)
    )
    _sell(company, books["customer"])
    _bill(company, _contact(company, name="Supplier", is_supplier=True), code, "100", DAY)
    _, parts = _file(company)
    assert [p[1:] for p in parts] == [("SKR", D(0), D(0), "C"), expected]
