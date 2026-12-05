"""Bank import, linking, the Match buttons and tenant isolation."""

import datetime as dt
from decimal import Decimal

import pytest

from ledgerax.bank import services
from ledgerax.bank.csv_import import StatementError, fingerprints, parse_amount, parse_csv
from ledgerax.bank.models import BankAccount, BankMatch, BankRule, BankTransaction
from ledgerax.bank.services import BankError
from ledgerax.books.chart import system_account
from ledgerax.books.models import LedgerAccount
from ledgerax.books.reports import balance
from ledgerax.core.rls import tenant_context
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.purchases.services import approve_bill, post_expense
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import create_credit_note, finalise

D = Decimal

ING = (
    '"Datum";"Naam / Omschrijving";"Rekening";"Tegenrekening";"Code";"Af Bij";'
    '"Bedrag (EUR)";"Mutatiesoort";"Mededelingen"\n'
    '"20261120";"Klant B.V.";"NL91INGB0001234567";"NL20RABO0123456789";"OV";"Bij";'
    '"1.149,50";"Overschrijving";"Factuur 2026-0001"\n'
    '"20261121";"ING Bank";"NL91INGB0001234567";"";"DV";"Af";"12,95";"Diversen";'
    '"Kosten zakelijk betalingsverkeer"\n'
)
RABO = (
    '"IBAN/BBAN","Munt","Datum","Bedrag","Tegenrekening IBAN/BBAN","Naam tegenpartij",'
    '"Omschrijving-1","Omschrijving-2","Volgnr"\n'
    '"NL20RABO0123456789","EUR","2026-11-22","-121,00","NL55ABNA0123456789",'
    '"Leverancier B.V.","Factuur F-1","","000000000000000101"\n'
)


def _invoice(books, total="950.00", date=dt.date(2026, 11, 2), contact=None):
    company = books["company"]
    inv = Invoice.objects.create(
        account=company.account,
        company=company,
        contact=contact or books["customer"],
        issue_date=date,
    )
    InvoiceLine.objects.create(
        invoice=inv, description="Consulting", quantity=D(1), unit_price=D(total), vat_code="S21"
    )
    return finalise(inv)


def _bill(books, ref="F-1", net="100.00"):
    company = books["company"]
    bill = Bill.objects.create(
        account=company.account,
        company=company,
        contact=books["supplier"],
        supplier_reference=ref,
        bill_date=dt.date(2026, 11, 4),
    )
    BillLine.objects.create(
        bill=bill,
        description="Laptop stand",
        expense_account=LedgerAccount.objects.get(company=company, code="4300"),
        vat_code="P21",
        net_amount=D(net),
    )
    return approve_bill(bill)


def _tx(books, amount, text="", name="", date=dt.date(2026, 11, 20)):
    account = services.default_bank_account(books["company"])
    from ledgerax.bank.csv_import import ParsedLine

    line = ParsedLine(date=date, amount=D(amount), counterparty_name=name, description=text)
    services.import_lines(account, [line], "test.csv")
    return BankTransaction.objects.filter(bank_account=account).order_by("-id").first()


# --- CSV ------------------------------------------------------------------------


def test_parse_amounts():
    assert parse_amount("1.234,56") == D("1234.56")
    assert parse_amount("-1,234.56") == D("-1234.56")
    assert parse_amount("€ 12,5") == D("12.50")
    assert parse_amount("+121.00") == D("121.00")
    with pytest.raises(StatementError):
        parse_amount("abc")


def test_parse_ing_and_rabobank_csv():
    ing = parse_csv(ING.encode("cp1252"))
    assert [(ln.date, ln.amount) for ln in ing] == [
        (dt.date(2026, 11, 20), D("1149.50")),
        (dt.date(2026, 11, 21), D("-12.95")),
    ]
    assert ing[0].counterparty_name == "Klant B.V."
    assert ing[0].counterparty_iban == "NL20RABO0123456789"
    assert ing[0].description == "Factuur 2026-0001"
    assert ing[0].own_iban == "NL91INGB0001234567"
    rabo = parse_csv(RABO.encode())
    assert rabo[0].amount == D("-121.00")
    assert rabo[0].counterparty_name == "Leverancier B.V."
    assert rabo[0].reference == "000000000000000101"


def test_parse_template_and_errors():
    lines = parse_csv(
        b"Date,Amount,Counterparty name,Counterparty IBAN,Description,Reference\n"
        b"05-11-2026,-10.00,Shop,,Coffee,\n05-11-2026,-10.00,Shop,,Coffee,\n"
    )
    assert len(lines) == 2
    assert len(set(fingerprints(lines))) == 2
    with pytest.raises(StatementError, match="date and amount"):
        parse_csv(b"foo,bar\n1,2\n")
    with pytest.raises(StatementError, match="Line 2"):
        parse_csv(b"Date,Amount\nyesterday,10\n")


def test_import_skips_duplicates_and_checks_iban(books):
    account = services.default_bank_account(books["company"])
    assert account.ledger_account == system_account(books["company"], "bank")
    account.iban = ""
    account.save()
    first = services.import_statement(account, ING.encode(), "ing.csv")
    assert (first.new, first.duplicates) == (2, 0)
    account.refresh_from_db()
    assert account.iban == "NL91INGB0001234567"  # learned from the file
    again = services.import_statement(account, ING.encode(), "ing.csv")
    assert (again.new, again.duplicates) == (0, 2)
    with pytest.raises(BankError, match="NL20RABO"):
        services.import_statement(account, RABO.encode(), "rabo.csv")
    # Nothing is matched or posted by an import.
    assert not BankMatch.objects.exists()
    assert balance(books["company"], "bank") == D(0)


def test_delete_import(books):
    account = services.default_bank_account(books["company"])
    account.iban = ""
    account.save()
    upload = services.import_statement(account, ING.encode(), "ing.csv").bank_import
    tx = upload.transactions.first()
    assert tx is not None
    services.link_ledger(tx, system_account(books["company"], "general_expense"))
    with pytest.raises(BankError):
        services.delete_import(upload)
    services.unlink(tx.matches.get())
    assert services.delete_import(upload) == 2


# --- Linking ------------------------------------------------------------------


def test_link_invoice_posts_payment_and_unlink_reverses(books):
    company = books["company"]
    inv = _invoice(books)
    tx = _tx(books, inv.total, f"Factuur {inv.number}")
    match = services.link_invoice(tx, inv)
    inv.refresh_from_db()
    tx.refresh_from_db()
    assert inv.status == Invoice.Status.PAID and inv.paid_on == tx.date
    assert tx.status == BankTransaction.Status.MATCHED
    assert balance(company, "bank") == inv.total
    assert balance(company, "receivables") == D(0)
    assert match.journal_entry is not None and match.journal_entry.source == "bank"
    services.unlink(match)
    inv.refresh_from_db()
    tx.refresh_from_db()
    assert inv.status == Invoice.Status.OPEN and inv.paid_on is None
    assert tx.status == BankTransaction.Status.UNMATCHED
    assert balance(company, "bank") == D(0)
    assert balance(company, "receivables") == inv.total


def test_partial_payments_and_one_line_for_two_invoices(books):
    a = _invoice(books, "100.00")
    b = _invoice(books, "200.00")
    tx = _tx(books, "200.00")
    services.link_invoice(tx, b, amount=D("200.00"))
    with pytest.raises(BankError, match="left to link"):
        services.link_invoice(tx, a)
    one = _tx(books, "163.00", "two invoices")
    m1 = services.link_invoice(one, a)  # 121.00, whole open amount
    services.link_invoice(one, b)  # 42 still open on b, 42 left on the line
    one.refresh_from_db()
    assert one.status == BankTransaction.Status.MATCHED
    assert m1.amount == D("121.00")
    # A partial payment leaves the invoice open.
    c = _invoice(books, "1000.00")
    part = _tx(books, "500.00")
    services.link_invoice(part, c)
    c.refresh_from_db()
    assert c.status == Invoice.Status.OPEN
    assert services.invoice_open_amount(c) == D("710.00")


def test_credit_note_refund_runs_the_other_way(books):
    inv = _invoice(books, "100.00")
    note = create_credit_note(inv)
    for ln in note.lines.all():
        ln.unit_price = D("50.00")
        ln.save()
    note = finalise(note)
    assert services.invoice_open_amount(note) == D("-60.50")
    # The customer pays the invoice minus the credit note in one transfer.
    tx = _tx(books, "60.50", f"{inv.number} minus {note.number}")
    services.link_invoice(tx, note)
    services.link_invoice(tx, inv)
    tx.refresh_from_db()
    inv.refresh_from_db()
    note.refresh_from_db()
    assert tx.status == BankTransaction.Status.MATCHED
    assert inv.status == note.status == Invoice.Status.PAID
    assert balance(books["company"], "receivables") == D(0)


def test_credit_note_refund_on_its_own(books):
    inv = _invoice(books, "100.00")
    services.link_invoice(_tx(books, "121.00"), inv)
    note = finalise(create_credit_note(inv))
    with pytest.raises(BankError, match="wrong way"):
        services.link_invoice(_tx(books, "121.00"), note, amount=D("121.00"))
    services.link_invoice(_tx(books, "-121.00", "refund"), note)
    note.refresh_from_db()
    assert note.status == Invoice.Status.PAID


def test_link_bill_expense_vat_and_ledger(books):
    company = books["company"]
    bill = _bill(books)
    services.link_bill(_tx(books, "-121.00", "F-1"), bill)
    bill.refresh_from_db()
    assert bill.status == Bill.Status.PAID
    assert balance(company, "payables") == D(0)
    exp = post_expense(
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
    before = balance(company, "bank")
    m = services.link_expense(_tx(books, "-23.40", "NS reizigers", date=dt.date(2026, 11, 3)), exp)
    assert m.journal_entry is None and balance(company, "bank") == before
    with pytest.raises(BankError, match="already linked"):
        services.link_expense(_tx(books, "-23.40"), exp)
    fees = _tx(books, "-12.95", "Kosten")
    services.link_ledger(fees, LedgerAccount.objects.get(company=company, code="4900"))
    assert balance(company, "bank") == before - D("12.95")
    with pytest.raises(BankError):
        services.link_ledger(_tx(books, "-1.00"), system_account(company, "bank"))


def test_wrong_company_is_refused(books):
    inv = _invoice(books)
    other = books["acme_hold"]
    from ledgerax.books.chart import ensure_chart

    ensure_chart(other)
    account = services.default_bank_account(other)
    from ledgerax.bank.csv_import import ParsedLine

    services.import_lines(account, [ParsedLine(dt.date(2026, 11, 5), inv.total)], "x.csv")
    tx = BankTransaction.objects.get(bank_account=account)
    with pytest.raises(BankError, match="another company"):
        services.link_invoice(tx, inv)


# --- Match buttons --------------------------------------------------------------


def test_match_all_links_certain_matches_and_rules_only(books):
    company = books["company"]
    inv = _invoice(books)
    bill = _bill(books)
    by_number = _tx(books, inv.total, f"Betaling factuur {inv.number}")
    by_name = _tx(books, "-121.00", "", name="Leverancier BV")
    unsure = _tx(books, "77.00", "who knows")
    fee = _tx(books, "-9.50", "Kosten zakelijk betalingsverkeer", name="ING")
    BankRule.objects.create(
        account=company.account,
        company=company,
        name="Bank fees",
        match_text="kosten zakelijk",
        ledger_account=LedgerAccount.objects.get(company=company, code="4900"),
    )
    result = services.auto_match(company)
    assert len(result.linked) == 3 and result.skipped == 1
    for tx in (by_number, by_name, fee):
        tx.refresh_from_db()
        assert tx.status == BankTransaction.Status.MATCHED
    unsure.refresh_from_db()
    assert unsure.status == BankTransaction.Status.UNMATCHED
    assert all(m.is_auto for m in BankMatch.objects.all())
    bill.refresh_from_db()
    assert bill.status == Bill.Status.PAID


def test_match_never_overwrites_existing_links(books):
    inv = _invoice(books)
    manual = _tx(books, "10.00", "manual part")
    services.link_invoice(manual, inv, amount=D("10.00"))
    # A certain-looking line for the rest is not auto-linked, because the
    # invoice already has a link.
    _tx(books, services.invoice_open_amount(inv), f"Factuur {inv.number}")
    assert services.auto_match(books["company"]).linked == []
    with pytest.raises(BankError, match="already has a bank link"):
        services.match_document(inv)
    # A partly linked bank line is never auto-matched either.
    other = _invoice(books, "50.00")
    half = _tx(books, "100.00", f"{other.number}")
    services.link_ledger(
        half, LedgerAccount.objects.get(company=books["company"], code="9000"), D("39.50")
    )
    assert services.auto_match(books["company"]).linked == []


def test_match_document_button(books):
    inv = _invoice(books)
    assert services.match_document(inv) is None  # no bank line yet
    tx = _tx(books, inv.total, name="Klant B.V.")
    m = services.match_document(inv)
    assert m is not None and m.transaction == tx and m.is_auto
    # Two equally good lines: nothing is linked.
    inv2 = _invoice(books, "300.00")
    _tx(books, inv2.total, name="Klant")
    _tx(books, inv2.total, name="Klant", date=dt.date(2026, 11, 21))
    assert services.match_document(inv2) is None
    assert services.candidate_lines(inv2)


# --- Isolation ------------------------------------------------------------------


def test_bank_rows_are_isolated_per_account(books):
    tx = _tx(books, "10.00")
    services.link_ledger(tx, LedgerAccount.objects.get(company=books["company"], code="9000"))
    with tenant_context(books["beta"].pk):
        assert not BankAccount.objects.exists()
        assert not BankTransaction.objects.exists()
        assert not BankMatch.objects.exists()
    with tenant_context(books["acme"].pk):
        assert BankTransaction.objects.count() == 1
