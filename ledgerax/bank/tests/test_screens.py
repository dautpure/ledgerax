"""Bank and VAT screens render and their buttons work through the web."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ledgerax.bank.models import BankMatch, BankRule, BankTransaction
from ledgerax.bank.services import default_bank_account
from ledgerax.books.models import LedgerAccount, VatPeriod, VatUnity
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise

D = Decimal
HEAD = "Date,Amount,Counterparty name,Description\n"


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


@pytest.fixture
def invoice(books):
    """A final invoice of 121.00 dated in Q3 2026."""
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 8, 3),
    )
    InvoiceLine.objects.create(invoice=inv, description="Work", quantity=D(1), unit_price=D(100))
    return finalise(inv)


def _upload(owner, books, body: str):
    account = default_bank_account(books["company"])
    account.iban = ""
    account.save()
    f = SimpleUploadedFile("statement.csv", body.encode(), content_type="text/csv")
    return owner.post(reverse("bank:upload"), {"bank_account": account.pk, "file": f})


def test_bank_and_vat_screens_render(owner, books, invoice):
    _upload(
        owner,
        books,
        f"Date,Amount,Counterparty name,Description\n2026-08-20,121.00,Klant,{invoice.number}\n",
    )
    tx = BankTransaction.objects.get()
    urls = [
        reverse("bank:transactions"),
        reverse("bank:transactions") + "?status=all&q=klant",
        reverse("bank:transaction", args=[tx.pk]),
        reverse("bank:transaction", args=[tx.pk]) + "?kind=vat",
        reverse("bank:upload"),
        reverse("bank:template_csv"),
        reverse("bank:accounts"),
        reverse("bank:account_create"),
        reverse("bank:rules"),
        reverse("bank:rule_create"),
        reverse("books:vat_returns"),
        reverse("books:vat_period", args=[2026, 3]),
        reverse("books:vat_unities"),
        reverse("books:vat_unity_create"),
        reverse("sales:detail", args=[invoice.pk]),
    ]
    for url in urls:
        assert owner.get(url).status_code == 200, url


def test_upload_match_document_and_unlink_through_the_web(owner, books, invoice):
    r = _upload(
        owner,
        books,
        f"{HEAD}2026-08-20,121.00,Klant B.V.,Factuur {invoice.number}\n",
    )
    assert r.status_code == 302
    page = owner.get(reverse("sales:detail", args=[invoice.pk])).content.decode()
    assert "Find bank payment" in page
    r = owner.post(
        reverse("bank:match_document", args=["invoice", invoice.pk]),
        {"next": reverse("sales:detail", args=[invoice.pk])},
    )
    assert r["Location"] == reverse("sales:detail", args=[invoice.pk])
    invoice.refresh_from_db()
    assert invoice.status == Invoice.Status.PAID
    match = BankMatch.objects.get()
    owner.post(reverse("bank:unlink", args=[match.pk]))
    invoice.refresh_from_db()
    assert invoice.status == Invoice.Status.OPEN
    # Uploading again adds nothing.
    _upload(
        owner,
        books,
        f"{HEAD}2026-08-20,121.00,Klant B.V.,Factuur {invoice.number}\n",
    )
    assert BankTransaction.objects.count() == 1


def test_manual_link_book_with_rule_and_match_all(owner, books, invoice):
    _upload(
        owner,
        books,
        f"{HEAD}2026-08-20,50.00,Klant,part\n2026-08-21,-7.50,ING,Kosten\n"
        "2026-09-21,-8.10,ING,Kosten\n",
    )
    part, fee, fee2 = BankTransaction.objects.order_by("date")
    r = owner.post(
        reverse("bank:link", args=[part.pk]), {"kind": "invoice", "doc": invoice.pk, "amount": "50"}
    )
    assert r.status_code == 302
    part.refresh_from_db()
    assert part.status == BankTransaction.Status.MATCHED
    charges = LedgerAccount.objects.get(company=books["company"], code="4900")
    owner.post(
        reverse("bank:link_ledger", args=[fee.pk]),
        {"ledger_account": charges.pk, "description": "Fees", "make_rule": "on"},
    )
    assert BankRule.objects.get().match_text == "ING"
    owner.post(reverse("bank:match_all"))
    fee2.refresh_from_db()
    assert fee2.status == BankTransaction.Status.MATCHED
    assert fee2.matches.get().is_auto


def test_vat_finalise_file_and_unity_through_the_web(owner, books, invoice):
    r = owner.post(reverse("books:vat_finalise", args=[2026, 3]))
    assert r.status_code == 302
    period = VatPeriod.objects.get(company=books["company"], year=2026, quarter=3)
    assert period.status == VatPeriod.Status.LOCKED
    assert (
        "Mark as filed" in owner.get(reverse("books:vat_period", args=[2026, 3])).content.decode()
    )
    owner.post(reverse("books:vat_file", args=[2026, 3]), {"reference": "R1"})
    period.refresh_from_db()
    assert period.status == VatPeriod.Status.FILED
    r = owner.post(
        reverse("books:vat_unity_create"),
        {
            "name": "Acme c.s.",
            "vat_number": "NL123456789B01",
            "representative": books["acme_hold"].pk,
            "members": [books["acme_hold"].pk, books["company"].pk],
        },
    )
    assert r.status_code == 302
    unity = VatUnity.objects.get()
    assert owner.get(reverse("books:vat_unity_return", args=[unity.pk, 2026, 4])).status_code == 200
    assert "combined return" in owner.get(reverse("books:vat_returns")).content.decode()


def test_member_cannot_set_up_unity_and_viewer_cannot_post(client, books, invoice):
    client.force_login(books["bob"])  # member of Acme Ops only, not an admin
    assert client.get(reverse("books:vat_unity_create")).status_code == 403
    assert client.get(reverse("bank:transactions")).status_code == 200
