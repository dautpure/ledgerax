"""Receipt inbox: reading (e-invoice and AI), checks, booking, scan limit, bank match, screens."""

import datetime as dt
import json
import zlib
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from urllib.parse import unquote

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ledgerax.bank.models import BankTransaction
from ledgerax.bank.services import auto_match, default_bank_account, suggestions
from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate
from ledgerax.core.rls import tenant_context
from ledgerax.demo.receipts_demo import receipt_png, ubl_invoice
from ledgerax.plans.models import Plan
from ledgerax.purchases.models import Bill, Expense
from ledgerax.receipts import ai_models, checks, reader, services, ubl
from ledgerax.receipts.extraction import Extraction, ReadLine, to_decimal
from ledgerax.receipts.models import Receipt

D = Decimal
TODAY = dt.date.today()


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def png(name="IMG_1.png"):
    return SimpleUploadedFile(name, receipt_png(["Albert Heijn", "TOTAAL 48,40"]))


def xml(name="inv.xml", number="HN-1", net="25.00"):
    data = ubl_invoice("Hostnet B.V.", "NL805936514B01", "34102633", number, TODAY, D(net), D(21))
    return SimpleUploadedFile(name, data)


class FakeClient:
    """Stands in for the Bedrock client; records the request, returns a fixed answer."""

    def __init__(self, answer, stop_reason="end_turn"):
        self.answer = answer
        self.stop_reason = stop_reason
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        text = self.answer if isinstance(self.answer, str) else json.dumps(self.answer)
        block = SimpleNamespace(type="text", text=text)
        return SimpleNamespace(stop_reason=self.stop_reason, content=[block])


AH_ANSWER = {
    "document_kind": "receipt",
    "supplier_name": "Albert Heijn",
    "supplier_vat": "",
    "supplier_kvk": "",
    "supplier_iban": "",
    "number": "0193",
    "date": TODAY.isoformat(),
    "due_date": "",
    "currency": "EUR",
    "total": "48.40",
    "card_last4": "4821",
    "lines": [
        {"description": "Coffee and paper", "vat_rate": "21", "net": "30.09", "vat": "6.32"},
        {"description": "Lunch", "vat_rate": "9", "net": "11.00", "vat": "0.99"},
    ],
    "confidence": {"supplier": 0.98, "date": 0.97, "number": 0.5, "total": 0.99, "lines": 0.9},
}


@pytest.fixture
def receipt(books, settings, django_capture_on_commit_callbacks):
    """A photo in Acme Ops' inbox, read by the (fake) AI."""
    company = books["company"]
    with django_capture_on_commit_callbacks(execute=True):
        r = services.add_files(company, [png()], books["alice"], Receipt.Source.CAMERA)[0]
    r.refresh_from_db()
    settings.LEDGERAX_RECEIPT_AI = "bedrock"
    company.account.receipt_ai_model = "haiku-4-5"
    company.account.save()
    services.read_receipt(r, client=FakeClient(AH_ANSWER))
    return r


# --- Parsing -----------------------------------------------------------------


def test_amounts_and_dates_as_printed():
    assert to_decimal("€ 1.250,00") == D("1250.00")
    assert to_decimal("1,250.50") == D("1250.50")
    assert to_decimal("12,5") == D("12.50")
    assert to_decimal("abc") is None


def test_ubl_invoice_is_read_exactly():
    found = ubl.read(xml().read(), "inv.xml")
    assert found is not None and found.method == "einvoice"
    assert (found.supplier_name, found.supplier_vat, found.supplier_kvk) == (
        "Hostnet B.V.",
        "NL805936514B01",
        "34102633",
    )
    assert found.total == D("30.25") and found.number == "HN-1"
    assert found.due_date == TODAY + dt.timedelta(days=14)
    assert [(ln.vat_rate, ln.net, ln.vat) for ln in found.lines] == [(D(21), D(25), D("5.25"))]


def test_ubl_inside_a_pdf_is_found():
    inner = zlib.compress(xml().read())
    pdf = (
        b"%PDF-1.7\n1 0 obj<</Filter/FlateDecode>>stream\n" + inner + b"\nendstream\nendobj\n%%EOF"
    )
    found = ubl.read(pdf, "invoice.pdf")
    assert found is not None and found.total == D("30.25")


def test_xml_that_is_not_ubl_or_has_a_dtd_is_ignored():
    assert ubl.read(b"<note>hi</note>", "x.xml") is None
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
        b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">&a;</Invoice>'
    )
    assert ubl.read(evil, "x.xml") is None


def test_ai_reader_sends_the_photo_and_parses_json():
    fake = FakeClient(AH_ANSWER)
    found = reader.read_with_ai(receipt_png(["x"]), "a.png", fake)
    call = fake.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["messages"][0]["content"][0]["type"] == "image"
    assert "thinking" not in call
    assert found.total == D("48.40") and found.card_last4 == "4821"
    assert [ln.vat_rate for ln in found.lines] == [D(21), D(9)]


@pytest.mark.parametrize(
    ("answer", "stop", "message"),
    [
        ("not json", "end_turn", "could not be understood"),
        (AH_ANSWER, "refusal", "declined"),
    ],
)
def test_ai_reader_failures(answer, stop, message):
    with pytest.raises(reader.ReadError, match=message):
        reader.read_with_ai(b"%PDF-1.7", "a.pdf", FakeClient(answer, stop))


def test_details_are_kept_when_the_ai_doubts_it_is_a_receipt(client, books, receipt):
    answer = {**AH_ANSWER, "document_kind": "other", "seen": "A letter from a shop."}
    services.read_receipt(receipt, client=FakeClient(answer))
    receipt.refresh_from_db()
    assert (
        receipt.read_note.startswith(reader.DOUBT) and "A letter from a shop." in receipt.read_note
    )
    assert receipt.read_method == Receipt.ReadMethod.AI and receipt.counts_as_scan
    assert receipt.supplier_name == "Albert Heijn" and receipt.total == D("48.40")
    assert len(receipt.lines) == 2
    login(client, books["alice"], books["company"])
    page = client.get(reverse("receipts:review", args=[receipt.pk])).content.decode()
    assert reader.DOUBT in page and "Albert Heijn" in page
    assert "Type in" not in client.get(reverse("receipts:inbox")).content.decode()
    services.read_receipt(receipt, client=FakeClient(AH_ANSWER))
    assert receipt.read_note == ""


def test_the_log_says_how_the_ai_answered_but_not_what_is_on_the_receipt(caplog):
    with caplog.at_level("INFO", logger="ledgerax.receipts.reader"):
        reader.read_with_ai(b"%PDF-1.7", "secret-name.pdf", FakeClient(AH_ANSWER))
    assert "stop=end_turn" in caplog.text and "file_bytes=8" in caplog.text
    assert "kind=receipt" in caplog.text and "supplier_name" in caplog.text
    assert not any(x in caplog.text for x in ("Albert Heijn", "48.40", "4821", "secret-name"))


def test_the_ai_says_what_it_sees_before_it_picks_a_kind():
    assert list(reader.SCHEMA["properties"]) == reader.SCHEMA["required"]
    assert reader.SCHEMA["required"][:2] == ["seen", "document_kind"]
    for kind in reader.SCHEMA["properties"]["document_kind"]["enum"]:
        assert f'"{kind}"' in reader.PROMPT


@pytest.mark.parametrize(
    ("kind", "note"),
    [
        ("receipt", ""),
        ("invoice", ""),
        ("payment_reminder", "payment reminder"),
        ("quote", "Wait for the invoice"),
        ("other", "doubts"),
    ],
)
def test_only_unusual_documents_get_a_warning(kind, note):
    answer = {**AH_ANSWER, "document_kind": kind, "seen": "An invoice from a shop."}
    found = reader.read_with_ai(b"%PDF-1.7", "a.pdf", FakeClient(answer))
    assert note in found.note and bool(found.note) == bool(note)
    assert found.total == D("48.40") and len(found.lines) == 2


@pytest.mark.parametrize("sign", ["", "-"])
def test_credit_note_is_read_as_money_back_and_books_as_a_bill(client, books, receipt, sign):
    lines = [{"description": "Paper", "vat_rate": "21", "net": f"{sign}10", "vat": f"{sign}2.10"}]
    total = f"{sign}12.10"
    answer = {**AH_ANSWER, "document_kind": "credit_note", "total": total, "lines": lines}
    services.read_receipt(receipt, client=FakeClient(answer))
    assert receipt.total == D("-12.10") and "Book it as a bill" in receipt.read_note
    assert (receipt.lines[0]["net"], receipt.lines[0]["vat"]) == ("-10.00", "-2.10")
    assert checks.can_book(checks.run(receipt))
    login(client, books["alice"], books["company"])
    page = client.get(reverse("receipts:review", args=[receipt.pk]))
    assert page.context["book_form"].initial["kind"] == "bill"
    services.book(receipt, books["alice"], kind="bill")
    entry = receipt.bill.journal_entry
    moved = {ln.ledger_account.code: ln.debit - ln.credit for ln in entry.lines.all()}
    assert sum(moved.values()) == 0
    assert D("-10.00") in moved.values() and D("-2.10") in moved.values()
    assert D("12.10") in moved.values()  # The supplier owes us.


def test_a_file_without_details_still_counts_as_a_scan(receipt):
    empty = dict.fromkeys(("supplier_name", "number", "date", "total", "card_last4"), "")
    answer = {**AH_ANSWER, **empty, "document_kind": "other", "lines": []}
    services.read_receipt(receipt, client=FakeClient(answer))
    assert receipt.read_note == reader.NOTHING_READ and receipt.counts_as_scan
    assert receipt.total is None and receipt.lines == []


def test_unsupported_type_is_not_sent():
    with pytest.raises(reader.ReadError, match="Only photos"):
        reader.read_with_ai(b"II*\x00", "scan.tif", FakeClient(AH_ANSWER))


# --- Reading into the inbox ----------------------------------------------------


def test_photo_without_ai_waits_to_be_typed_in(books, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        r = services.add_files(books["company"], [png()], books["alice"])[0]
    r.refresh_from_db()
    assert r.status == Receipt.Status.TO_REVIEW and r.read_method == Receipt.ReadMethod.NONE
    assert "AI reading is off" in r.read_note and not r.counts_as_scan


def test_einvoice_is_read_and_suggests_supplier_and_account(
    books, django_capture_on_commit_callbacks
):
    company = books["company"]
    books["supplier"].vat_number = "NL805936514B01"
    books["supplier"].save()
    with django_capture_on_commit_callbacks(execute=True):
        r = services.add_files(company, [xml()], books["alice"])[0]
    r.refresh_from_db()
    assert r.read_method == Receipt.ReadMethod.EINVOICE and not r.counts_as_scan
    assert r.contact == books["supplier"] and r.total == D("30.25")
    line = r.lines[0]
    assert line["tax_rate"] == default_tax_rate(company, "P21").pk
    assert LedgerAccount.objects.get(pk=line["account"]).code == "4500"


def test_ai_read_receipt_counts_as_scan(receipt):
    assert receipt.read_method == Receipt.ReadMethod.AI and receipt.counts_as_scan
    assert receipt.status == Receipt.Status.TO_REVIEW
    assert [LedgerAccount.objects.get(pk=ln["account"]).code for ln in receipt.lines] == [
        "4500",
        "4410",
    ]
    assert checks.low_confidence_fields(receipt) == ["number"]


def test_scan_limit_warns_by_default_and_can_enforce(books, settings, receipt):
    account = books["acme"]
    account.plan = Plan.objects.create(name="Tiny", code="tiny", max_receipt_scans=1)
    account.save()
    usage = services.scan_usage(account)
    assert (usage.used, usage.limit, usage.reached, usage.enforced) == (1, 1, True, False)
    settings.LEDGERAX_RECEIPT_AI = "bedrock"
    second = Receipt.objects.create(company=books["company"], file_name="b.png")
    from ledgerax.attachments import services as attachments

    attachments.add(second, [png("b.png")], books["alice"])
    services.read_receipt(second, client=FakeClient(AH_ANSWER))
    assert second.read_method == Receipt.ReadMethod.AI  # warn: still read
    settings.LEDGERAX_RECEIPT_SCAN_LIMIT_MODE = "enforce"
    third = Receipt.objects.create(company=books["company"], file_name="c.png")
    attachments.add(third, [png("c.png")], books["alice"])
    fake = FakeClient(AH_ANSWER)
    services.read_receipt(third, client=fake)
    assert third.read_method == Receipt.ReadMethod.NONE and not fake.calls
    assert "used up" in third.read_note


def test_core_plan_has_50_scans_and_receipt_capture():
    core = Plan.objects.get(code="core")
    assert core.max_receipt_scans == 50
    assert core.features.filter(code="receipt_capture", is_available=True).exists()
    assert Plan.objects.get(code="enterprise").max_receipt_scans is None


def bedrock(monkeypatch, status, body):
    """Let the real Bedrock client talk to a stub; returns the requests it made."""
    import anthropic
    import httpx2

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
    seen = []

    def answer(request):
        seen.append(request)
        return httpx2.Response(status, json=body)

    real = cast(anthropic.AnthropicBedrock, reader._client())
    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(answer))
    client = real.copy(http_client=http, max_retries=0)
    monkeypatch.setattr(reader, "_client", lambda: client)
    return seen


@pytest.mark.parametrize(
    ("code", "effort", "version"),
    [
        ("haiku-4-5", None, "bedrock-2023-05-31"),
        ("haiku-5-5", "medium", "2026-10-21"),
        ("sonnet-5-5", "medium", "2026-10-21"),
    ],
)
def test_ai_request_fits_the_model(monkeypatch, code, effort, version):
    model = ai_models.BY_CODE[code]
    message = {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": "claude",
        "content": [{"type": "text", "text": json.dumps(AH_ANSWER)}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    seen = bedrock(monkeypatch, 200, message)
    found = reader.read_with_ai(b"%PDF-1.4", "receipt.pdf", model=model)
    assert found.supplier_name == "Albert Heijn"
    assert seen[0].url.host == "bedrock-runtime.eu-central-1.amazonaws.com"
    assert unquote(seen[0].url.path) == f"/model/{model.profile}/invoke"
    body = json.loads(seen[0].content)
    assert body["anthropic_version"] == version
    assert body["output_config"].get("effort") == effort
    assert body["output_config"]["format"]["schema"] == reader.SCHEMA


def test_default_model_stays_in_the_eu():
    assert ai_models.DEFAULT.profile == "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert all(m.profile.startswith("eu.") for m in ai_models.MODELS)


@pytest.mark.parametrize(
    ("status", "note"), [(403, "not available"), (404, "not available"), (503, "Read again later")]
)
def test_note_says_if_reading_again_helps(monkeypatch, status, note):
    bedrock(monkeypatch, status, {"message": "no"})
    with pytest.raises(reader.ReadError, match=note):
        reader.read_with_ai(b"%PDF-1.4", "receipt.pdf")


# --- Checks ------------------------------------------------------------------


def test_checks_sums_and_vat(receipt):
    assert checks.can_book(checks.run(receipt))
    receipt.total = D("50.00")
    results = checks.run(receipt)
    assert not checks.can_book(results)
    assert any(c.code == "sum" and c.level == "error" for c in results)
    receipt.total = D("48.40")
    receipt.lines[0]["vat"] = "7.00"
    receipt.lines[0]["net"] = "29.41"
    assert any(c.code == "vat_math" for c in checks.run(receipt))


def test_vat_number_format():
    assert checks.vat_number_ok("NL805936514B01")
    assert not checks.vat_number_ok("NL12345")
    assert checks.vat_number_ok("DE123456789")


def test_same_file_twice_is_a_duplicate(
    books, receipt, settings, django_capture_on_commit_callbacks
):
    settings.LEDGERAX_RECEIPT_AI = "off"
    with django_capture_on_commit_callbacks(execute=True):
        again = services.add_files(books["company"], [png("copy.png")], books["alice"])[0]
    again.refresh_from_db()
    again.supplier_name, again.total, again.receipt_date = "Albert Heijn", D("48.40"), TODAY
    again.lines = receipt.lines
    results = checks.run(again)
    assert any(c.code == "duplicate" and c.level == "error" for c in results)
    services.not_duplicate(again, books["alice"])
    assert checks.can_book(checks.run(again))


# --- Booking -----------------------------------------------------------------


def test_book_as_expenses_one_per_vat_rate(books, receipt):
    booked = services.book(receipt, books["alice"])
    assert [e.gross_amount for e in booked] == [D("36.41"), D("11.99")]
    assert [e.vat_amount for e in booked] == [D("6.32"), D("0.99")]
    assert all(e.receipt == receipt and e.journal_entry_id for e in booked)
    receipt.refresh_from_db()
    assert receipt.status == Receipt.Status.BOOKED and receipt.booked_as == "expense"
    from ledgerax.attachments import services as attachments

    assert attachments.for_record(booked[0]).count() == 1
    with pytest.raises(services.ReceiptError):
        services.book(receipt, books["alice"])


def test_book_as_bill_creates_supplier(books, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        r = services.add_files(books["company"], [xml()], books["alice"])[0]
    r.refresh_from_db()
    bill = services.book(r, books["alice"], kind=Receipt.BookedAs.BILL)[0]
    assert isinstance(bill, Bill) and bill.status == Bill.Status.OPEN
    assert (bill.total, bill.supplier_reference) == (D("30.25"), "HN-1")
    assert bill.contact.name == "Hostnet B.V." and bill.contact.is_supplier
    r.refresh_from_db()
    assert r.bill == bill


def test_errors_block_booking(books, receipt):
    receipt.total = None
    receipt.save()
    with pytest.raises(services.ReceiptError, match="total"):
        services.book(receipt, books["alice"])


def test_reject_keeps_the_file(books, receipt):
    services.reject(receipt, books["alice"], "Private purchase")
    receipt.refresh_from_db()
    assert receipt.status == Receipt.Status.REJECTED
    assert services.receipt_file(receipt) is not None
    with pytest.raises(services.ReceiptError):
        services.book(receipt, books["alice"])


# --- Bank ----------------------------------------------------------------------


def test_bank_line_suggests_the_whole_receipt(books, receipt):
    company = books["company"]
    services.book(receipt, books["alice"])
    from ledgerax.bank.csv_import import ParsedLine
    from ledgerax.bank.services import import_lines

    bank = default_bank_account(company)
    line = ParsedLine(
        date=TODAY,
        amount=D("-48.40"),
        counterparty_name="Albert Heijn",
        description="BEA Albert Heijn 1427 pas 4821",
    )
    import_lines(bank, [line], "test.csv")
    tx = BankTransaction.objects.filter(bank_account=bank).order_by("-id").first()
    assert tx is not None
    best = suggestions(tx)[0]
    assert best.kind == "receipt" and best.obj == receipt and best.score == 95
    result = auto_match(company)
    tx.refresh_from_db()
    assert result.linked and tx.remaining == 0
    assert Expense.objects.filter(receipt=receipt, bank_matches__isnull=False).count() == 2


# --- Isolation and screens -------------------------------------------------------------


def test_receipts_are_isolated_between_tenants(client, books, receipt):
    with tenant_context(books["beta"].pk):
        assert not Receipt.objects.exists()
    with tenant_context(books["acme"].pk):
        assert Receipt.objects.count() == 1
    login(client, books["carol"], books["beta_co"])
    assert client.get(reverse("receipts:review", args=[receipt.pk])).status_code == 404


def test_inbox_upload_review_and_book_screens(client, books, django_capture_on_commit_callbacks):
    login(client, books["alice"], books["company"])
    assert client.get(reverse("receipts:inbox")).status_code == 200
    with django_capture_on_commit_callbacks(execute=True):
        r = client.post(reverse("receipts:upload"), {"files": [xml()], "source": "upload"})
    assert r.status_code == 302
    receipt = Receipt.objects.get()
    page = client.get(reverse("receipts:review", args=[receipt.pk]))
    assert page.status_code == 200 and b"Hostnet" in page.content
    line = receipt.lines[0]
    data = {
        "supplier_name": "Hostnet B.V.",
        "receipt_date": TODAY.isoformat(),
        "total": "30.25",
        "number": "HN-1",
        "supplier_vat": "NL805936514B01",
        "supplier_kvk": "34102633",
        "due_date": "",
        "form-TOTAL_FORMS": "1",
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "1",
        "form-MAX_NUM_FORMS": "1000",
        "form-0-description": "Hosting",
        "form-0-tax_rate": line["tax_rate"],
        "form-0-account": line["account"],
        "kind": "expense",
        "paid_from": "bank",
        "action": "book",
    }
    r = client.post(reverse("receipts:review", args=[receipt.pk]), data)
    assert r.status_code == 302
    receipt.refresh_from_db()
    assert receipt.status == Receipt.Status.BOOKED
    assert Expense.objects.get(receipt=receipt).gross_amount == D("30.25")
    rows = client.get(reverse("receipts:inbox") + "?tab=booked", HTTP_HX_REQUEST="true")
    assert b"Booked as expense" in rows.content


def test_read_only_user_cannot_upload(client, books):
    from ledgerax.tenancy.models import Membership

    Membership.objects.filter(company=books["company"], user=books["bob"]).update(
        role=Membership.Role.READ_ONLY
    )
    login(client, books["bob"], books["company"])
    assert client.post(reverse("receipts:upload"), {"files": [png()]}).status_code == 403


def test_manual_extraction_book(books, receipt):
    """Edited lines (typed in) are what gets booked."""
    services.apply_extraction(
        receipt,
        Extraction(
            method="ai",
            supplier_name="Shop",
            date=TODAY,
            total=D("12.10"),
            lines=[ReadLine("Pens", D(21), D("10.00"), D("2.10"))],
            confidence={},
        ),
    )
    receipt.save()
    booked = services.book(receipt, books["alice"], paid_from=Expense.PaidFrom.CASH)
    assert len(booked) == 1 and booked[0].paid_from == "cash"


def test_the_scan_counter_refreshes_with_the_list(client, books, receipt):
    login(client, books["alice"], books["company"])
    url = reverse("receipts:inbox")
    page = client.get(url).content.decode()
    assert page.count('id="ai-scans"') == 1 and "hx-swap-oob" not in page
    part = client.get(url, HTTP_HX_REQUEST="true").content.decode()
    counter = part[part.index('id="ai-scans"') :]
    assert 'hx-swap-oob="true"' in counter and ">1</p>" in counter
    assert part.index("<tr") < part.index("<template>")  # htmx needs the rows first.
    company = books["company"]
    company.account.receipt_ai_model = ""
    company.account.save()
    assert "ai-scans" not in client.get(url, HTTP_HX_REQUEST="true").content.decode()
