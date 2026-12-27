"""The reconciliation screen: tabs, filters, suggestions, and where the buttons lead."""

import datetime as dt
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ledgerax.bank.csv_import import ParsedLine
from ledgerax.bank.models import BankAccount, BankImport, BankMatch, BankRule, BankTransaction
from ledgerax.bank.services import default_bank_account, import_lines
from ledgerax.books.models import LedgerAccount
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise

D = Decimal
URL = reverse("bank:transactions")


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


@pytest.fixture
def lines(books):
    """An invoice of 121.00 and three bank lines: its payment, a fee with a rule, and a stranger."""
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 8, 3),
    )
    InvoiceLine.objects.create(invoice=inv, description="Work", quantity=D(1), unit_price=D(100))
    inv = finalise(inv)
    BankRule.objects.create(
        account=company.account,
        company=company,
        name="Fees",
        match_text="Kosten",
        ledger_account=LedgerAccount.objects.get(company=company, code="4900"),
    )
    import_lines(
        default_bank_account(company),
        [
            ParsedLine(dt.date(2026, 8, 20), D("121.00"), "Klant", "", f"Factuur {inv.number}"),
            ParsedLine(dt.date(2026, 8, 21), D("-7.50"), "ING", "", "Kosten"),
            ParsedLine(dt.date(2026, 8, 22), D("500.00"), "Onbekend", "", "Termijn 1"),
        ],
        "a.csv",
    )
    paid, fee, stranger = BankTransaction.objects.order_by("date")
    return {"invoice": inv, "paid": paid, "fee": fee, "stranger": stranger}


def _shown(owner, **query):
    """Ids of the listed lines for a query, and the page's context."""
    r = owner.get(URL, query)
    assert r.status_code == 200
    return [tx.pk for tx, _ in r.context["rows"]], r.context


def test_tabs_count_and_filter(owner, lines):
    todo, ctx = _shown(owner)
    assert len(todo) == 3
    assert ctx["totals"].counts == {"todo": 3, "suggested": 2, "matched": 0, "all": 3}
    assert ctx["totals"].open_amount == D("613.50")
    assert _shown(owner, status="suggested")[0] == [lines["fee"].pk, lines["paid"].pk]
    assert _shown(owner, status="matched")[0] == []


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ({"dir": "out"}, ["fee"]),
        ({"dir": "in"}, ["stranger", "paid"]),
        ({"q": "500,00"}, ["stranger"]),
        ({"q": "7.50"}, ["fee"]),
        ({"q": "termijn"}, ["stranger"]),
        ({"q": "nan"}, []),
        ({"from": "2026-08-21", "to": "2026-08-21"}, ["fee"]),
        ({"from": "2026-13-99", "account": "x", "line": "²", "upload": "999"}, None),
    ],
)
def test_filters(owner, lines, query, expected):
    want = [lines[k].pk for k in expected or ["stranger", "fee", "paid"]] if expected != [] else []
    assert _shown(owner, **query)[0] == want


def test_upload_filter_and_history(owner, lines, books):
    upload = BankImport.objects.get()
    assert len(_shown(owner, upload=upload.pk)[0]) == 3
    owner.post(reverse("bank:match_all"))
    body = owner.get(reverse("bank:upload")).content.decode()
    assert "2 of 3 matched" in body
    assert "isn't available yet" in body  # no pretended bank feed


def test_panel_confirm_opens_the_next_line(owner, lines):
    r = owner.get(URL, {"line": lines["fee"].pk})
    assert r.context["panel"]["rule"].name == "Fees"
    assert r.context["after"] == lines["paid"].pk
    assert "Apply this rule" in r.content.decode()
    r = owner.get(URL, {"line": lines["paid"].pk})
    assert r.context["panel"]["best"].suggestion.obj == lines["invoice"]
    body = r.content.decode()
    nxt = f"{URL}?line={lines['fee'].pk}"
    assert f'name="next" value="{nxt}"' in body
    r = owner.post(
        reverse("bank:link", args=[lines["paid"].pk]),
        {"kind": "invoice", "doc": lines["invoice"].pk, "next": nxt, "stay": URL},
    )
    assert r["Location"] == nxt
    # The confirmed line, opened again, shows its link.
    r = owner.get(URL, {"line": lines["paid"].pk})
    assert "Linked to" in r.content.decode()


def test_failed_or_partial_link_keeps_the_line_open(owner, lines, books):
    stay = f"{URL}?line={lines['stranger'].pk}"
    form = {"next": URL, "stay": stay}
    pk = lines["stranger"].pk
    r = owner.post(reverse("bank:link_ledger", args=[pk]), form)
    assert r["Location"] == stay
    r = owner.post(
        reverse("bank:link", args=[pk]), {"kind": "invoice", "doc": lines["invoice"].pk, **form}
    )
    assert r["Location"] == stay
    r = owner.get(stay)
    assert r.context["panel"]["remaining"] == D("379.00")


def test_upload_and_auto_match_only_touches_the_new_file(owner, lines, books):
    account = BankAccount.objects.get()
    body = "Date,Amount,Counterparty name,Description\n2026-09-21,-8.10,ING,Kosten\n"

    def upload(**extra):
        """Upload the file with an optional button value."""
        f = SimpleUploadedFile("b.csv", body.encode(), content_type="text/csv")
        return owner.post(
            reverse("bank:upload"), {"bank_account": account.pk, "file": f, **extra}, follow=True
        )

    r = upload(match="1")
    assert "1 matched, 0 left to match" in r.content.decode()
    assert BankMatch.objects.get().transaction.description == "Kosten"
    lines["fee"].refresh_from_db()
    assert lines["fee"].status == BankTransaction.Status.UNMATCHED
    body = body.replace("8.10", "8.20")
    upload()
    assert BankMatch.objects.count() == 1  # "Upload only" links nothing


def test_another_companys_line_and_upload_stay_hidden(owner, lines, books):
    company = books["acme_hold"]
    other = import_lines(
        default_bank_account(company),
        [ParsedLine(dt.date(2026, 8, 20), D("9.00"), "Geheim")],
        "secret.csv",
    )
    r = owner.get(
        URL, {"line": BankTransaction.objects.get(amount=9).pk, "upload": other.bank_import.pk}
    )
    assert "Geheim" not in r.content.decode() and "secret.csv" not in r.content.decode()


def test_screen_uses_a_fixed_number_of_queries(owner, lines, books, django_assert_max_num_queries):
    account = default_bank_account(books["company"])
    import_lines(
        account,
        [ParsedLine(dt.date(2026, 9, 1), D(n), "X", "", str(n)) for n in range(1, 60)],
        "many.csv",
    )
    with django_assert_max_num_queries(60):
        owner.get(URL)
