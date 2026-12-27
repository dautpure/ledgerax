"""The XAF 4.0 audit file: valid against the official schema and equal to the ledger."""

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from ledgerax.books import audit_file, year_end
from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, JournalLine, LedgerAccount, TaxRate
from ledgerax.books.posting import Line, post_entry, reverse_entry
from ledgerax.books.tax import ensure_tax_rates
from ledgerax.core.models import AuditEvent
from ledgerax.tenancy.models import AccountUser, Membership

D = Decimal
NS = {"x": audit_file.NAMESPACE}
# Belastingdienst, ODB, package XMLAuditfile-Financieel-XAF-v-4.0.3.
SCHEMA = etree.XMLSchema(
    etree.parse(Path(__file__).parent / "schemas" / "XmlAuditfileFinancieel4.0.xsd")
)


def _parse(result):
    """Parse a file after checking it against the official schema."""
    doc = etree.fromstring(result.content)
    SCHEMA.assertValid(doc)
    return doc


def _signed(nodes, amount="x:amnt", side="x:amntTp"):
    """Add up amounts, debit positive."""
    return sum(
        (
            D(n.findtext(amount, namespaces=NS))
            * (1 if n.findtext(side, namespaces=NS) == "D" else -1)
            for n in nodes
        ),
        D(0),
    )


def _sale(company, date, nets, vat, *, code="S21", contact=None, reference="INV-1"):
    """Post an invoice with one revenue line per net amount."""
    revenue = LedgerAccount.objects.filter(company=company, type="revenue")[0]
    vat_key = {"S21": "vat_high", "SOT": "vat_other"}[code]
    return post_entry(
        company,
        date,
        "Invoice & <more>",
        [
            Line(
                system_account(company, "receivables"),
                debit=sum(nets, vat),
                contact=contact,
            ),
            *(Line(revenue, credit=n, vat_code=code) for n in nets),
            Line(system_account(company, vat_key), credit=vat, vat_code=code),
        ],
        source=JournalEntry.Source.INVOICE,
        reference=reference,
    )


def _cost(company, date, amount):
    """Post a cost paid from the bank."""
    post_entry(
        company,
        date,
        "Cost",
        [
            Line(LedgerAccount.objects.filter(company=company, type="expense")[0], debit=amount),
            Line(system_account(company, "bank"), credit=amount),
        ],
        source=JournalEntry.Source.BANK,
    )


def test_file_is_valid_and_matches_the_ledger(books):
    company = books["company"]
    company.address_line, company.city = "Lange Voorhout 12-B", "Den Haag"
    company.save()
    _sale(company, dt.date(2025, 3, 1), [D("100.00")], D("21.00"), contact=books["customer"])
    _sale(company, dt.date(2026, 1, 31), [D("200.00")], D("42.00"), contact=books["customer"])
    _cost(company, dt.date(2026, 12, 31), D("50.00"))
    fy = year_end.fiscal_year(company, 2026)

    result = audit_file.build(fy, today=dt.date(2027, 1, 5))
    doc = _parse(result)

    lines = doc.findall(".//x:trLine", NS)
    ledger = JournalLine.objects.filter(entry__company=company, entry__date__year=2026)
    assert result.entries == 2 and len(lines) == ledger.count() == result.lines
    assert _signed(lines) == 0
    group = doc.find(".//x:transactions", NS)
    assert group.findtext("x:linesCount", namespaces=NS) == str(len(lines))
    assert D(group.findtext("x:totalDebit", namespaces=NS)) == result.total == D("292.00")
    assert D(group.findtext("x:totalCredit", namespaces=NS)) == result.total
    assert [j.text for j in doc.findall(".//x:jrnID", NS)] == ["SALES", "BANK"]
    periods = [p.text for p in doc.findall(".//x:transaction/x:periodNumber", NS)]
    assert periods == ["1", "12"]
    assert doc.findtext(".//x:header/x:fiscalYear", namespaces=NS) == "2026"
    street = doc.find("x:company/x:streetAddress", NS)
    assert [n.text for n in street][:3] == ["Lange Voorhout", "12", "-B"]
    # Every account, contact and VAT code used is described in the file.
    for used, known in (
        (".//x:trLine/x:accID", ".//x:ledgerAccount/x:accID"),
        (".//x:obLine/x:accID", ".//x:ledgerAccount/x:accID"),
        (".//x:trLine/x:custSupID", ".//x:customerSupplier/x:custSupID"),
        (".//x:vat/x:vatID", ".//x:vatCode/x:vatID"),
    ):
        assert {n.text for n in doc.findall(used, NS)} <= {n.text for n in doc.findall(known, NS)}
    customer = doc.find(".//x:customerSupplier", NS)
    assert customer.findtext("x:opBalDesc", namespaces=NS) == "121.00"
    assert customer.findtext("x:clBalDesc", namespaces=NS) == "363.00"


def test_opening_balance_includes_profit_of_years_not_closed(books):
    company = books["company"]
    _sale(company, dt.date(2025, 3, 1), [D("100.00")], D("21.00"))
    doc = _parse(audit_file.build(year_end.fiscal_year(company, 2026)))
    rows = {
        n.findtext("x:accID", namespaces=NS): _signed([n]) for n in doc.findall(".//x:obLine", NS)
    }
    equity = year_end.equity_target(company).code
    receivable = system_account(company, "receivables").code
    vat = system_account(company, "vat_high").code
    assert rows == {receivable: D("121.00"), vat: D("-21.00"), equity: D("-100.00")}


def test_closing_entry_only_when_asked_for(books):
    company = books["company"]
    _cost(company, dt.date(2024, 5, 1), D("50.00"))
    fy = year_end.close_year(year_end.fiscal_year(company, 2024))
    doc = _parse(audit_file.build(fy))
    assert [j.text for j in doc.findall(".//x:jrnID", NS)] == ["BANK"]
    doc = _parse(audit_file.build(fy, include_closing=True))
    closing = doc.xpath(".//x:journal[x:jrnID='CLOSING']/x:transaction", namespaces=NS)
    assert [t.findtext("x:periodNumber", namespaces=NS) for t in closing] == ["13"]
    # Closed: the next year opens with the loss in equity, exactly once.
    following = year_end.fiscal_year(company, 2025)
    opening = audit_file.opening_balances(following)
    assert sum(opening.values()) == 0
    assert opening[year_end.equity_target(company).pk] == D("50.00")
    # Reopened: the closing entry and its reversal stay out together.
    year_end.reopen_year(fy)
    assert audit_file.build(fy).entries == 1
    assert audit_file.build(fy, include_closing=True).entries == 3


def test_vat_is_shared_over_lines_and_adds_up(books):
    company = books["company"]
    _sale(company, dt.date(2026, 2, 1), [D("0.33"), D("0.33"), D("0.34")], D("0.21"))
    doc = _parse(audit_file.build(year_end.fiscal_year(company, 2026)))
    parts = doc.findall(".//x:vat", NS)
    assert [p.findtext("x:vatAmnt", namespaces=NS) for p in parts] == ["0.07", "0.07", "0.07"]
    assert _signed(parts, "x:vatAmnt", "x:vatAmntTp") == D("-0.21")
    assert {D(p.findtext("x:vatPerc", namespaces=NS)) for p in parts} == {D(21)}


def test_custom_rate_and_reversal(books):
    company = books["company"]
    ensure_tax_rates(company)
    TaxRate.objects.create(company=company, name="Sports 13%", treatment="SOT", rate=D("13.00"))
    entry = _sale(company, dt.date(2026, 2, 1), [D("99.99")], D("13.00"), code="SOT")
    reverse_entry(entry)
    doc = _parse(audit_file.build(year_end.fiscal_year(company, 2026)))
    parts = doc.findall(".//x:vat", NS)
    assert {p.findtext("x:vatPerc", namespaces=NS) for p in parts} == {"13.00"}
    assert [p.findtext("x:vatAmntTp", namespaces=NS) for p in parts] == ["C", "D"]
    assert [j.text for j in doc.findall(".//x:jrnID", NS)] == ["SALES"]


def test_reverse_charge_shows_vat_owed_and_deducted(books):
    company = books["company"]
    cost = LedgerAccount.objects.filter(company=company, type="expense")[0]
    post_entry(
        company,
        dt.date(2026, 2, 1),
        "Software",
        [
            Line(cost, debit=D("100.00"), vat_code="PEU"),
            Line(system_account(company, "vat_input"), debit=D("21.00"), vat_code="PEU"),
            Line(system_account(company, "vat_reverse"), credit=D("21.00"), vat_code="PEU"),
            Line(
                system_account(company, "payables"),
                credit=D("100.00"),
                contact=books["eu_supplier"],
            ),
        ],
        source=JournalEntry.Source.BILL,
    )
    doc = _parse(audit_file.build(year_end.fiscal_year(company, 2026)))
    parts = doc.findall(".//x:vat", NS)
    assert sorted(p.findtext("x:vatAmntTp", namespaces=NS) for p in parts) == ["C", "D"]
    assert {p.findtext("x:vatAmnt", namespaces=NS) for p in parts} == {"21.00"}


def test_demo_books_give_valid_files(db):
    """Every kind of posting the app makes, for every demo company and year."""
    from ledgerax.demo.services import seed_demo
    from ledgerax.tenancy.models import Company

    seed_demo(accounts=1)
    built = 0
    for company in Company.objects.filter(account__is_demo=True):
        ensure_chart(company)
        for fy in year_end.fiscal_years(company):
            result = audit_file.build(fy, include_closing=True)
            doc = _parse(result)
            in_year = JournalEntry.objects.filter(
                company=company, date__gte=fy.start, date__lte=fy.end
            )
            assert result.entries == in_year.count()
            for entry in doc.findall(".//x:transaction", NS):
                assert _signed(entry.findall("x:trLine", NS)) == 0
            assert _signed(doc.findall(".//x:obLine", NS)) == 0
            # The VAT shown with the lines is the VAT in the ledger.
            booked = JournalLine.objects.filter(
                entry__in=in_year,
                ledger_account__system_key__in=audit_file._VAT_KEYS,
            ).exclude(vat_code="")
            assert _signed(doc.findall(".//x:vat", NS), "x:vatAmnt", "x:vatAmntTp") == sum(
                (line.debit - line.credit for line in booked), D(0)
            )
            built += bool(result.lines)
    assert built >= 4


def test_empty_broken_year_and_odd_characters(books):
    company = books["acme_hold"]
    ensure_chart(company)
    company.fiscal_year_start_month = 7
    company.name = "Hold\x0bing & Zoon"
    company.save()
    result = audit_file.build(year_end.fiscal_year(company, 2025))
    doc = _parse(result)
    assert doc.findtext(".//x:header/x:fiscalYear", namespaces=NS) == "2025-2026"
    assert doc.findtext("x:company/x:companyName", namespaces=NS) == "Holding & Zoon"
    assert result.lines == 0


@pytest.mark.parametrize("role", ["read_only", "accountant_read", "member"])
def test_everyone_who_reads_the_ledger_can_download(client, books, role):
    company = books["company"]
    _cost(company, dt.date.today(), D("50.00"))
    Membership.objects.filter(user=books["bob"]).update(role=role)
    client.force_login(books["bob"])
    year = year_end.year_of(company, dt.date.today())
    assert "Audit file" in client.get("/ledger/audit-file/").content.decode()
    resp = client.get(f"/ledger/audit-file/{year}/download/")
    assert resp.status_code == 200 and resp["Content-Disposition"].endswith(f'-{year}.xaf"')
    SCHEMA.assertValid(etree.fromstring(resp.content))
    event = AuditEvent.objects.get(action="export.audit_file")
    assert event.actor_id == books["bob"].pk and event.account_id == company.account_id
    assert client.get("/ledger/audit-file/1999/download/").status_code == 404


def test_not_in_a_log_in_as_session_and_not_for_other_tenants(client, books):
    company = books["company"]
    _cost(company, dt.date.today(), D("50.00"))
    year = year_end.year_of(company, dt.date.today())
    client.force_login(books["alice"])
    client.post(f"/users/{books['bob'].pk}/login-as/")
    assert client.get("/ledger/audit-file/").status_code == 200
    assert client.get(f"/ledger/audit-file/{year}/download/").status_code == 403
    assert AccountUser.objects.filter(user=books["carol"]).count() == 1
    client.force_login(books["carol"])
    body = client.get(f"/ledger/audit-file/{year}/download/").content.decode()
    assert "Beta B.V." in body and "Acme" not in body
