"""Sample bank statements: every bank layout reads back and pays the open items once."""

import datetime as dt
import io
import zipfile
from decimal import Decimal

import pytest
from django.test import override_settings
from django.urls import reverse

from ledgerax.bank import reconcile, samples, services
from ledgerax.bank.csv_import import ParsedLine, parse_csv
from ledgerax.bank.models import BankTransaction
from ledgerax.bank.tests.test_bank import _bill, _invoice
from ledgerax.books.models import LedgerAccount
from ledgerax.purchases.models import Bill, Expense
from ledgerax.purchases.services import post_expense
from ledgerax.sales.models import Invoice

D = Decimal
TODAY = dt.date(2026, 12, 5)


@pytest.fixture
def open_items(books):
    """Eight open invoices, two open bills and one expense paid from the bank."""
    company = books["company"]
    invoices = [
        _invoice(books, total=f"{100 * (n + 1)}.00", date=dt.date(2026, 10, 1 + n))
        for n in range(8)
    ]
    bills = [_bill(books, ref="F-1"), _bill(books, ref="F-2", net="250.00")]
    expense = post_expense(
        Expense(
            company=company,
            date=dt.date(2026, 11, 3),
            merchant="NS",
            description="Train",
            expense_account=LedgerAccount.objects.get(company=company, code="4200"),
            vat_code="P9",
            gross_amount=D("23.40"),
        )
    )
    return {"invoices": invoices, "bills": bills, "expense": expense}


def test_each_open_item_is_in_exactly_one_file(books, open_items):
    company = books["company"]
    built = samples.build_samples(company, TODAY)
    assert built.covered == 11
    for bank in samples.BANKS:
        lines = parse_csv(samples.sample_file(company, bank, today=TODAY))
        assert lines, bank
        assert all(ln.date <= TODAY for ln in lines)
        # Every layout reads back with the amounts that were written.
        assert sum(ln.amount for ln in lines) == sum(ln.amount for ln in built.lines[bank])
    documents = [ln for lines in built.lines.values() for ln in lines if ln.kind != "fee"]
    numbers = [i.number for i in open_items["invoices"]]
    for number in numbers:
        assert sum(number in ln.description for ln in documents) <= 1


def test_bank_layouts_keep_names_signs_and_references(books, open_items):
    company = books["company"]
    first = open_items["invoices"][0]
    found: dict[str, list] = {}
    for bank in samples.BANKS:
        for ln in parse_csv(samples.sample_file(company, bank, today=TODAY)):
            found.setdefault(bank, []).append(ln)
    everything = [ln for lines in found.values() for ln in lines]
    pay = next(ln for ln in everything if first.number in ln.description)
    assert pay.amount == first.total
    assert pay.counterparty_name == "Klant B.V." or "Klant B.V." in pay.description
    knab_fee = next(ln for ln in found["knab"] if "Knab" in ln.description)
    assert knab_fee.amount == D("-6.95")  # unsigned amount + CreditDebet column
    ing_fee = next(ln for ln in found["ing"] if "betalingsverkeer" in ln.description)
    assert ing_fee.amount == D("-12.95")  # Af Bij column


def test_uploading_all_files_and_match_all_pays_the_books(books, open_items):
    company = books["company"]
    account = services.default_bank_account(company)
    account.iban = "NL91INGB0001234567"
    account.save()
    for bank in samples.BANKS:
        data = samples.sample_file(company, bank, account, today=TODAY)
        services.import_statement(account, data, samples.file_name(bank, company, TODAY))
    # Same files again: nothing new.
    again = services.import_statement(
        account, samples.sample_file(company, "ing", account, today=TODAY), "again.csv"
    )
    assert again.new == 0
    result = services.auto_match(company)
    assert result.linked
    bills = Bill.objects.filter(pk__in=[b.pk for b in open_items["bills"]])
    assert all(b.status == Bill.Status.PAID for b in bills)
    paid = Invoice.objects.filter(company=company, status=Invoice.Status.PAID).count()
    assert 0 < paid < 8  # the part payment and name-only lines are left for the user
    assert BankTransaction.objects.filter(
        company=company, status=BankTransaction.Status.UNMATCHED
    ).exists()
    # After matching, what is paid no longer shows up in a new sample.
    assert samples.build_samples(company, TODAY).covered < 11


def test_sample_downloads_only_where_demo_tools_are_on(client, books, open_items):
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    account = services.default_bank_account(books["company"])
    page = client.get(reverse("bank:upload"))
    assert b"Sample statements" in page.content
    response = client.get(reverse("bank:sample_zip"), {"account": account.pk})
    assert response.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert len(names) == 5 and all(n.endswith(".csv") for n in names)
    one = client.get(reverse("bank:sample_csv", args=["rabobank"]))
    assert one.status_code == 200 and one["Content-Type"] == "text/csv"
    assert client.get(reverse("bank:sample_csv", args=["nope"])).status_code == 404
    # In CAMT.053 and MT940 the balance follows on from what is uploaded already.
    for n, (file_format, extension) in enumerate((("camt", ".xml"), ("mt940", ".940"))):
        bank = ["ing", "rabobank"][n]
        r = client.get(
            reverse("bank:sample_csv", args=[bank]),
            {"account": account.pk, "format": file_format},
        )
        assert r["Content-Disposition"].endswith(f'{extension}"')
        services.import_statement(account, r.content, f"s{extension}")
    checks = reconcile.balance_checks(books["company"])
    assert [c.gap for c in checks.values()] == [None, 0]
    with override_settings(LEDGERAX_DEMO_TOOLS_ENABLED=False):
        assert b"Sample statements" not in client.get(reverse("bank:upload")).content
        assert client.get(reverse("bank:sample_zip")).status_code == 404


def test_payment_already_on_an_unlinked_bank_line_is_left_out(books, open_items):
    company = books["company"]
    bill = open_items["bills"][0]
    services.import_lines(
        services.default_bank_account(company),
        [ParsedLine(dt.date(2026, 11, 20), -bill.total, "Leverancier B.V.", "", "Overboeking")],
        "earlier.csv",
    )
    built = samples.build_samples(company, TODAY)
    assert built.covered == 10
    texts = [ln.description for lines in built.lines.values() for ln in lines]
    assert "Factuur F-1" not in texts and "Factuur F-2" in texts
