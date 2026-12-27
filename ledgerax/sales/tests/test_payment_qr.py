"""Payment QR code on the printed invoice: contents, when it shows, and the IBAN check."""

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

import pytest
import segno
from django.urls import reverse

from ledgerax.bank.models import BankTransaction
from ledgerax.bank.services import default_bank_account, link_invoice
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.payment_qr import is_valid_iban, payment_qr
from ledgerax.sales.services import create_credit_note, finalise, record_payment

IBAN = "NL91 ABNA 0417 1643 00"
CAPTION = "Scan en betaal met uw bankapp"


@pytest.fixture
def invoice(books):
    """A final invoice of EUR 1,149.50 from a company with a valid IBAN."""
    company = books["company"]
    company.iban = IBAN
    company.save()
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 11, 2),
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Consulting", quantity=10, unit_price=Decimal("95"), vat_code="S21"
    )
    return finalise(inv)


def _payload(invoice):
    """Return the lines of text the QR code of an invoice is made from."""
    with patch("segno.make_qr", wraps=segno.make_qr) as make:
        assert payment_qr(invoice) is not None
    return make.call_args.args[0].decode("utf-8").split("\n")


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


def test_qr_holds_iban_amount_and_invoice_number(invoice):
    assert _payload(invoice) == [
        "BCD",
        "002",
        "1",
        "SCT",
        "",
        "Acme Ops B.V.",
        "NL91ABNA0417164300",
        "EUR1149.5",
        "",
        "",
        "2026-0001",
    ]
    qr = payment_qr(invoice)
    assert qr is not None and isinstance(qr.code.version, int)
    assert qr.code.error == "M" and qr.code.version <= 13


def test_long_and_accented_names_fit(invoice):
    invoice.company.name = "Café Ünal " * 12
    assert _payload(invoice)[5] == ("Café Ünal " * 12)[:70].strip()


def test_partly_paid_invoice_asks_for_the_rest(invoice, owner):
    account = default_bank_account(invoice.company)
    tx = BankTransaction.objects.create(
        account=invoice.account,
        company=invoice.company,
        bank_account=account,
        date=dt.date(2026, 11, 9),
        amount=Decimal("1000.00"),
    )
    link_invoice(tx, invoice)
    invoice.refresh_from_db()
    qr = payment_qr(invoice)
    assert qr is not None and qr.amount == Decimal("149.50")
    page = owner.get(reverse("sales:print", args=[invoice.pk])).content.decode()
    assert "€ 149,50 nog te betalen" in page


def test_no_qr_when_there_is_nothing_to_pay(invoice):
    note = finalise(create_credit_note(invoice))
    assert payment_qr(note) is None
    invoice.refresh_from_db()
    assert payment_qr(invoice) is None  # credited


def test_no_qr_on_drafts_and_paid_invoices(invoice):
    assert payment_qr(record_payment(invoice, dt.date(2026, 11, 10))) is None
    assert payment_qr(Invoice(company=invoice.company, total=Decimal("10"))) is None


def test_print_shows_qr_and_payment_details(invoice, owner):
    page = owner.get(reverse("sales:print", args=[invoice.pk])).content.decode()
    assert CAPTION in page and "<svg" in page
    assert IBAN in page and "€ 1.149,50" in page
    assert "no valid IBAN" not in owner.get(reverse("sales:detail", args=[invoice.pk])).text


@pytest.mark.parametrize("iban", ["", "NL91 ABNA 0417 1643 01"])
def test_without_valid_iban_the_invoice_prints_without_qr(invoice, owner, iban):
    invoice.company.iban = iban
    invoice.company.save()
    page = owner.get(reverse("sales:print", args=[invoice.pk])).content.decode()
    assert CAPTION not in page and "Wij verzoeken u € 1.149,50" in page
    assert "no valid IBAN" in owner.get(reverse("sales:detail", args=[invoice.pk])).text


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        (IBAN, True),
        ("be71 0961 2345 6769", True),
        ("NL91ABNA0417164301", False),
        ("NL91", False),
        ("", False),
    ],
)
def test_iban_check_digits(value, valid):
    assert is_valid_iban(value) is valid
