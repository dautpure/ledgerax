"""Transfers between own accounts, the closing balance check, and confirming several lines."""

import datetime as dt
from decimal import Decimal

import pytest
from django.urls import reverse

from ledgerax.bank import reconcile, services
from ledgerax.bank.csv_import import ParsedLine
from ledgerax.bank.models import BankAccount, BankImport, BankMatch, BankRule, BankTransaction
from ledgerax.bank.sample_formats import camt053
from ledgerax.books.models import LedgerAccount
from ledgerax.books.reports import balance_of
from ledgerax.purchases.models import Expense
from ledgerax.purchases.services import post_expense
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise

D = Decimal
MAIN, SAVE = "NL91INGB0001234567", "NL20INGB0007654321"
DAY = dt.date(2026, 11, 20)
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
def accounts(books):
    """The main account and a savings account of Acme Ops."""
    company = books["company"]
    main = services.default_bank_account(company)
    main.iban = MAIN
    main.save()
    ledger = LedgerAccount.objects.create(
        account=company.account, company=company, code="1110", name="Savings", type="asset"
    )
    savings = BankAccount.objects.create(
        account=company.account, company=company, name="Savings", iban=SAVE, ledger_account=ledger
    )
    return main, savings


def _line(account, amount, *, name="Acme Ops", iban="", date=DAY, text=""):
    """Import one bank line."""
    before = set(BankTransaction.objects.values_list("pk", flat=True))
    services.import_lines(account, [ParsedLine(date, D(amount), name, iban, text)], "x.csv")
    return BankTransaction.objects.exclude(pk__in=before).get()


def _transit(company):
    """Balance of Money in transit."""
    return balance_of(LedgerAccount.objects.get(company=company, system_key="transit"))


def test_transfer_is_counted_once_whichever_side_comes_first(owner, accounts, books):
    main, savings = accounts
    out = _line(main, "-2500.00", iban=SAVE)
    # Only one statement is in: auto-match knows the account number and books one side.
    services.auto_match(books["company"])
    out.refresh_from_db()
    assert out.status == "matched"
    assert balance_of(main.ledger_account) == -2500 and balance_of(savings.ledger_account) == 0
    assert _transit(books["company"]) == 2500
    page = owner.get(URL, {"status": "all"}).content.decode()
    assert "in transit between your own accounts" in page
    assert "Waiting for the line on that account" in page

    into = _line(savings, "2500.00", iban=MAIN, date=DAY + dt.timedelta(days=1))
    services.auto_match(books["company"])
    assert balance_of(savings.ledger_account) == 2500
    assert _transit(books["company"]) == 0
    a, b = BankMatch.objects.get(transaction=out), BankMatch.objects.get(transaction=into)
    assert a.other_side == b and b.other_side == a
    assert "in transit between" not in owner.get(URL).content.decode()

    # Removing one side leaves the other booked, waiting again.
    services.unlink(b)
    a.refresh_from_db()
    assert a.other_side is None and _transit(books["company"]) == 2500


def test_both_lines_present_link_together_from_the_panel(owner, accounts, books):
    main, savings = accounts
    out = _line(main, "-100.00", name="Acme Ops")
    into = _line(savings, "100.00", name="Acme Ops")
    r = owner.get(URL, {"line": out.pk})
    best = r.context["panel"]["best"]
    assert best.suggestion.kind == "transfer" and best.suggestion.obj == into
    assert "Transfer to Savings" in r.content.decode()
    owner.post(reverse("bank:link", args=[out.pk]), {"kind": "transfer", "doc": into.pk})
    assert not BankTransaction.objects.exclude(status="matched").exists()
    assert _transit(books["company"]) == 0
    assert owner.get(reverse("bank:transaction", args=[out.pk])).status_code == 200


def test_booking_to_another_bank_ledger_or_own_account_is_a_transfer(owner, accounts, books):
    main, savings = accounts
    first, second = _line(main, "-10.00", name="X"), _line(main, "-20.00", name="Y")
    owner.post(
        reverse("bank:link_ledger", args=[first.pk]),
        {"ledger_account": savings.ledger_account_id},
    )
    page = owner.get(URL, {"line": second.pk}).content.decode()
    assert "Transfer between your own accounts" in page
    owner.post(reverse("bank:link", args=[second.pk]), {"kind": "own_account", "doc": savings.pk})
    assert _transit(books["company"]) == 30
    assert balance_of(savings.ledger_account) == 0
    assert {m.transfer_account for m in BankMatch.objects.all()} == {savings}


def test_old_direct_booking_is_not_counted_again(accounts, books):
    """Before Money in transit existed, a transfer was booked straight to the other bank account."""
    main, savings = accounts
    out = _line(main, "-75.00", iban=SAVE)
    entry = services._post(out, savings.ledger_account, D("-75.00"), "Savings", "", None)
    services._create(out, "ledger", D("-75.00"), entry, ledger_account=savings.ledger_account)
    into = _line(savings, "75.00", iban=MAIN)
    services.auto_match(books["company"])
    match = BankMatch.objects.get(transaction=into)
    assert match.journal_entry is None
    assert match.other_side == BankMatch.objects.get(transaction=out)
    assert balance_of(savings.ledger_account) == 75
    # The posting covers both sides, so removing it opens both lines again.
    services.unlink(BankMatch.objects.get(transaction=out))
    assert not BankMatch.objects.exists()
    assert set(BankTransaction.objects.values_list("status", flat=True)) == {"unmatched"}
    assert balance_of(savings.ledger_account) == 0


def test_third_party_with_the_same_amount_is_not_a_transfer(accounts, books):
    main, savings = accounts
    out = _line(main, "-100.00", name="Leverancier", iban="NL55ABNA0123456789")
    _line(savings, "100.00", name="Acme Ops", iban=MAIN)
    assert not [s for s in services.suggestions(out) if s.kind == "transfer"]


def _books_check(account):
    """The books next to the bank's latest balance."""
    check = reconcile.books_check(account, reconcile.balance_checks(account.company))
    assert check is not None
    return check


def _upload(account, amounts, opening, day, iban=MAIN):
    """Upload a CAMT file with one line per amount, all on the closing day."""
    lines = [ParsedLine(day, D(a), f"P{n}", "", f"{day} {n}") for n, a in enumerate(amounts)]
    return services.import_statement(
        account, camt053(lines, iban, D(opening), day), f"{day}.xml"
    ).bank_import


def test_closing_balances_show_a_missing_period(owner, accounts, books):
    main, _ = accounts
    company = books["company"]
    first = _upload(main, ["100.00"], "1000.00", dt.date(2026, 10, 1))
    third = _upload(main, ["5.00"], "1150.00", dt.date(2026, 10, 3))
    checks = reconcile.balance_checks(company)
    assert checks[first.pk].gap is None
    assert checks[third.pk].gap == 50
    assert "50,00 missing" in owner.get(reverse("bank:upload")).content.decode()
    # The day in between arrives later: everything adds up.
    second = _upload(main, ["50.00"], "1100.00", dt.date(2026, 10, 2))
    checks = reconcile.balance_checks(company)
    assert checks[second.pk].gap == 0 and checks[third.pk].gap == 0
    assert reconcile.known_balance(main)[0] == D("1155.00")
    # A later line of the closing day itself isn't held against the older statement.
    _line(main, "7.00", date=dt.date(2026, 10, 3))
    assert reconcile.balance_checks(company)[third.pk].gap == 0
    assert reconcile.known_balance(main)[0] == D("1162.00")


def test_books_check_explains_the_difference(owner, accounts, books):
    main, _ = accounts
    company = books["company"]
    _upload(main, ["-10.00", "25.00"], "0.00", DAY)
    check = _books_check(main)
    assert (check.bank, check.books, check.to_match, check.unexplained) == (15, 0, 15, 0)
    assert (
        "exactly the lines still to match" in owner.get(URL, {"account": main.pk}).content.decode()
    )
    ledger = LedgerAccount.objects.get(company=company, code="4900")
    for tx in BankTransaction.objects.all():
        services.link_ledger(tx, ledger)
    assert "The books agree with the bank" in owner.get(URL, {"account": main.pk}).content.decode()
    BankImport.objects.update(closing_balance=D("20.00"))
    page = owner.get(URL, {"account": main.pk})
    assert page.context["check"].unexplained == 5
    assert "is not explained by lines still to match" in page.content.decode()


def test_books_check_knows_expenses_are_booked_before_they_are_matched(accounts, books):
    main, _ = accounts
    company = books["company"]
    expense = Expense(
        account=company.account,
        company=company,
        user=books["alice"],
        date=DAY,
        merchant="NS",
        expense_account=LedgerAccount.objects.get(company=company, code="4200"),
        vat_code="P9",
        gross_amount=D("23.40"),
    )
    expense.paid_from = "bank"
    post_expense(expense, books["alice"])
    _upload(main, ["-23.40"], "0.00", DAY)
    check = _books_check(main)
    assert (check.books, check.to_match, check.unexplained) == (D("-23.40"), D("-23.40"), 0)
    services.link_expense(BankTransaction.objects.get(), expense)
    check = _books_check(main)
    assert (check.bank - check.books, check.expenses, check.unexplained) == (0, 0, 0)


def test_closing_balance_can_be_typed(owner, accounts, books, client):
    main, _ = accounts
    _line(main, "10.00")
    upload = BankImport.objects.get()
    url = reverse("bank:upload_balance", args=[upload.pk])
    assert url in owner.get(reverse("bank:upload")).content.decode()
    assert "2026-11-20" in owner.get(url).content.decode()
    assert owner.post(url, {"closing_balance": "", "closing_date": ""}).status_code == 200
    owner.post(url, {"closing_balance": "510.00", "closing_date": "2026-11-20"})
    upload.refresh_from_db()
    assert upload.closing_balance == 510
    other = services.default_bank_account(books["beta_co"])
    services.import_lines(other, [ParsedLine(DAY, D(1))], "o.csv")
    theirs = BankImport.objects.get(company=books["beta_co"])
    assert owner.get(reverse("bank:upload_balance", args=[theirs.pk])).status_code == 404


@pytest.fixture
def pickable(accounts, books):
    """An invoice with its payment, a fee with a rule, and a line nothing fits."""
    main, _ = accounts
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=books["customer"],
        issue_date=dt.date(2026, 11, 3),
    )
    InvoiceLine.objects.create(invoice=inv, description="Work", quantity=D(1), unit_price=D(100))
    inv = finalise(inv)
    rule = BankRule.objects.create(
        account=company.account,
        company=company,
        name="Fees",
        match_text="Kosten",
        ledger_account=LedgerAccount.objects.get(company=company, code="4900"),
    )
    paid = _line(main, "121.00", name="Klant", text=f"Factuur {inv.number}")
    fee = _line(main, "-7.50", name="ING", text="Kosten")
    stranger = _line(main, "3.33", name="Onbekend")
    return inv, rule, paid, fee, stranger


def test_confirm_selected_links_ticked_lines_only(owner, pickable, books):
    inv, rule, paid, fee, stranger = pickable
    page = owner.get(URL).content.decode()
    picks = [f"{paid.pk}:invoice:{inv.pk}", f"{fee.pk}:rule:{rule.pk}"]
    assert all(f'value="{p}"' in page for p in picks)
    assert f'value="{stranger.pk}:' not in page
    r = owner.post(reverse("bank:confirm_selected"), {"pick": picks[:1], "next": URL}, follow=True)
    assert "Confirmed 1 match." in r.content.decode()
    inv.refresh_from_db()
    assert inv.status == "paid"
    fee.refresh_from_db()
    assert fee.status == "unmatched"
    # Ticking a suggestion that no longer holds links nothing.
    bad = [picks[0], f"{fee.pk}:invoice:{inv.pk}", "x", "1:2"]
    r = owner.post(reverse("bank:confirm_selected"), {"pick": bad}, follow=True)
    assert "2 lines skipped" in r.content.decode()
    assert BankMatch.objects.count() == 1


def test_confirm_both_sides_of_a_transfer_and_foreign_lines(owner, accounts, books):
    main, savings = accounts
    out, into = _line(main, "-40.00", iban=SAVE), _line(savings, "40.00", iban=MAIN)
    result = services.confirm_many(
        books["company"], [(out.pk, "transfer", into.pk), (into.pk, "transfer", out.pk)]
    )
    assert len(result.linked) == 1 and result.skipped == 0
    result = services.confirm_many(books["beta_co"], [(out.pk, "transfer", into.pk)])
    assert not result.linked and result.skipped == 1
