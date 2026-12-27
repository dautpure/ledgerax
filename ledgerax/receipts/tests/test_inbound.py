"""Receipts by e-mail: addresses, reading a mail, duplicates, the signed endpoint, screens."""

import datetime as dt
import time
from decimal import Decimal
from email.message import EmailMessage

import pytest
from django.core.management import CommandError, call_command
from django.urls import reverse

from ledgerax.core.models import AuditEvent
from ledgerax.core.rls import tenant_context
from ledgerax.demo.receipts_demo import ubl_invoice
from ledgerax.purchases.models import Bill
from ledgerax.receipts import checks, inbound
from ledgerax.receipts.models import InboundAddress, InboundEmail, Receipt
from ledgerax.receipts.sample_mail import logo_png, sample_mail
from ledgerax.receipts.webhook import sign
from ledgerax.tenancy.models import Membership

D = Decimal
TODAY = dt.date.today()
JPG = b"\xff\xd8\xff" + b"x" * 200_000
PDF = b"%PDF-1.4 not a real document"


def login(client, user, company):
    client.force_login(user)
    session = client.session
    session["active_company_id"] = company.pk
    session.save()
    return client


def mail(files=(), *, sender="alice@example.com", message_id="<1@example.com>", subject="Factuur"):
    """A mail with ``(name, maintype, subtype, data)`` attachments."""
    m = EmailMessage()
    m["From"], m["Subject"] = sender, subject
    if message_id:
        m["Message-ID"] = message_id
    m.set_content("Zie bijlage")
    for name, maintype, subtype, data in files:
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return m.as_bytes()


def ubl(number="HN-1", net="25.00"):
    return ubl_invoice("Hostnet B.V.", "NL805936514B01", "34102633", number, TODAY, D(net), D(21))


def invoice(number="HN-1", net="25.00"):
    return ("factuur.xml", "application", "xml", ubl(number, net))


@pytest.fixture
def to(books):
    """Acme Ops' receipt address."""
    return inbound.full_address(inbound.address_for(books["company"]))


@pytest.fixture
def ingest(books, django_capture_on_commit_callbacks):
    """Ingest a mail without a tenant, as the endpoint does, and read the receipts."""

    def run(raw, *recipients):
        with django_capture_on_commit_callbacks(execute=True), tenant_context(None):
            return inbound.ingest(raw, recipients)

    return run


# --- Addresses ---------------------------------------------------------------


def test_address_is_stable_hard_to_guess_and_holds_the_account(books, to):
    company = books["company"]
    label = inbound.label_from(f"Receipts <{to.upper()}>")
    assert label == inbound.address_for(company).label
    assert label.startswith("acme-ops-bv-")
    assert inbound.account_in(label) == company.account_id
    assert inbound.new_label(company) != label


@pytest.mark.parametrize(
    "address",
    [
        "receipts@in.ledgerax.test",
        "info+acme-1k7q2mz@in.ledgerax.test",
        "receipts+acme-1k7q2mz@elsewhere.test",
        "receipts+acme@in.ledgerax.test",
        "receipts+' or 1=1@in.ledgerax.test",
        "",
    ],
)
def test_other_addresses_are_ignored(address):
    label = inbound.label_from(address)
    assert label is None


def test_large_account_ids_survive_the_label(books):
    company = books["company"]
    company.account_id = 987654321
    assert inbound.account_in(inbound.new_label(company)) == 987654321


# --- Filing ------------------------------------------------------------------


def test_e_invoice_becomes_a_receipt_to_review_never_booked(books, to, ingest):
    [record] = ingest(mail([invoice()]), to)
    receipt = Receipt.objects.get(inbound_email=record)
    assert receipt.company == books["company"]
    assert receipt.source == Receipt.Source.EMAIL
    assert receipt.get_source_display() == "Email-in"
    assert receipt.status == Receipt.Status.TO_REVIEW
    assert (receipt.supplier_name, receipt.number, receipt.total) == (
        "Hostnet B.V.",
        "HN-1",
        D("30.25"),
    )
    assert receipt.receipt_date == TODAY
    assert receipt.file_name == "factuur.xml"
    assert (record.sender, record.subject, record.known_sender) == (
        "alice@example.com",
        "Factuur",
        True,
    )
    assert not Bill.objects.exists()
    event = AuditEvent.objects.get(action="receipt.email_in")
    assert event.account_id == books["company"].account_id
    assert "Email-in" in event.summary


def test_pdf_and_photo_are_kept_logos_and_other_files_skipped(to, ingest):
    raw = mail(
        [
            ("bon.pdf", "application", "pdf", PDF),
            ("photo.jpg", "image", "jpeg", JPG),
            ("logo.png", "image", "png", logo_png()),
            ("prices.docx", "application", "octet-stream", b"PK\x03\x04"),
            ("fake.pdf", "application", "pdf", b"MZ not a pdf"),
            ("data.xml", "application", "xml", b"<orders/>"),
            ("copy.pdf", "application", "pdf", PDF),
        ]
    )
    [record] = ingest(raw, to)
    assert sorted(record.receipts.values_list("file_name", flat=True)) == ["bon.pdf", "photo.jpg"]
    assert record.files_added == 2
    reasons = {s["name"]: s["reason"] for s in record.skipped}
    assert reasons["logo.png"].startswith("Small picture")
    assert reasons["prices.docx"].startswith("Not a PDF")
    assert "not a real pdf" in reasons["fake.pdf"].lower()
    assert "not an e-invoice" in reasons["data.xml"]
    assert reasons["copy.pdf"] == "Attached twice"


def test_more_files_than_one_upload_allows(to, ingest):
    files = [(f"{i}.pdf", "application", "pdf", PDF + bytes([i])) for i in range(32)]
    [record] = ingest(mail(files), to)
    assert record.files_added == 30
    assert len(record.skipped) == 2


def test_daily_limit(to, ingest, monkeypatch):
    monkeypatch.setattr(inbound, "MAX_PER_DAY", 1)
    ingest(mail([invoice()]), to)
    [record] = ingest(mail([invoice("HN-2")], message_id="<2@example.com>"), to)
    assert record.files_added == 0
    assert "in a day" in record.skipped[0]["reason"]


def test_mail_without_receipt_is_listed(to, ingest):
    [record] = ingest(mail(), to)
    assert record.files_added == 0
    assert record.skipped == []


def test_mail_forwarded_as_attachment_is_opened(to, ingest):
    from email import message_from_bytes, policy

    outer = EmailMessage()
    outer["From"] = "alice@example.com"
    outer.set_content("FYI")
    outer.add_attachment(message_from_bytes(mail([invoice()]), policy=policy.default))
    [record] = ingest(outer.as_bytes(), to)
    assert record.receipts.get().number == "HN-1"


def test_attachment_without_a_name_gets_one(to, ingest):
    m = EmailMessage()
    m["From"] = "alice@example.com"
    m.set_content("x")
    m.add_attachment(PDF, maintype="application", subtype="pdf")
    [record] = ingest(m.as_bytes(), to)
    assert record.receipts.get().file_name.endswith(".pdf")


@pytest.mark.parametrize("message_id", ["<1@example.com>", ""])
def test_the_same_mail_twice_counts_once(to, ingest, message_id):
    raw = mail([invoice()], message_id=message_id)
    assert len(ingest(raw, to)) == 1
    assert ingest(raw, to) == []
    assert Receipt.objects.count() == 1


def test_unknown_sender_is_flagged_contacts_are_not(books, to, ingest):
    [stranger] = ingest(mail(sender="x@evil.test"), to)
    assert not stranger.known_sender
    # Carol is a user of another account, so a stranger here.
    [other] = ingest(mail(sender="carol@example.com", message_id="<2@e>"), to)
    assert not other.known_sender
    supplier = books["supplier"]
    supplier.email = "Facturen@leverancier.test"
    supplier.save()
    [known] = ingest(mail(sender="facturen@leverancier.test", message_id="<3@e>"), to)
    assert known.known_sender


def test_broken_mail_does_not_crash(to, ingest):
    [record] = ingest(b"\xff\xfe\x00 this is not a mail", to)
    assert record.files_added == 0
    [record] = ingest(b"From: =?utf-8?q?=FF?= <@>\nSubject: \xff\xfe\n\nhi", to)
    assert record.files_added == 0


# --- Isolation ---------------------------------------------------------------


def test_each_company_gets_its_own_mail(books, to, ingest):
    beta = inbound.full_address(inbound.address_for(books["beta_co"]))
    records = ingest(mail([invoice()]), to, beta, to)
    assert {r.company_id for r in records} == {books["company"].pk, books["beta_co"].pk}
    with tenant_context(books["acme"].pk):
        assert Receipt.objects.get().company == books["company"]
        assert InboundEmail.objects.get().company == books["company"]
        assert InboundAddress.objects.get().company == books["company"]
    with tenant_context(None):
        assert not InboundEmail.objects.exists()
        assert not InboundAddress.objects.exists()


def test_label_with_another_account_id_finds_nothing(books, to, ingest):
    label = inbound.address_for(books["company"]).label
    beta_id = inbound._base36(books["beta"].pk)
    forged = f"{label.rsplit('-', 1)[0]}-{beta_id}{label[-6:]}"
    assert ingest(mail([invoice()]), f"receipts+{forged}@in.ledgerax.test") == []
    assert not Receipt.objects.exists()


# --- Duplicates --------------------------------------------------------------


def _bill(books, reference="HN-1", **kw):
    return Bill.objects.create(
        account=books["acme"],
        company=books["company"],
        contact=books["supplier"],
        supplier_reference=reference,
        bill_date=TODAY - dt.timedelta(days=90),
        **kw,
    )


def _duplicate_links(receipt):
    return [c.link for c in checks.run(receipt) if c.code == "duplicate" and c.level == "error"]


@pytest.mark.parametrize("same", ["name", "vat"])
def test_invoice_number_already_on_a_bill_is_flagged(books, to, ingest, same):
    supplier = books["supplier"]
    if same == "name":
        supplier.name = "HOSTNET B.V."
    else:
        supplier.vat_number = "NL805936514B01"
    supplier.save()
    bill = _bill(books, "hn-1")  # other date, amount and case: the number is what counts
    [record] = ingest(mail([invoice()]), to)
    receipt = record.receipts.get()
    assert _duplicate_links(receipt) == [reverse("purchases:bill_detail", args=[bill.pk])]
    assert receipt.status == Receipt.Status.TO_REVIEW


def test_number_is_enough_when_total_and_date_are_unread(books):
    _bill(books)
    receipt = Receipt.objects.create(
        company=books["company"], supplier_name="Leverancier B.V.", number="HN-1"
    )
    assert len(_duplicate_links(receipt)) == 1


def test_same_number_from_another_supplier_or_company_is_fine(books, to, ingest):
    _bill(books)  # Leverancier B.V., not Hostnet
    [record] = ingest(mail([invoice()]), to)
    assert _duplicate_links(record.receipts.get()) == []


# --- Endpoint ----------------------------------------------------------------


def post(client, raw, recipients, *, key="test-inbound-secret", stamp=None):
    stamp = str(int(time.time()) if stamp is None else stamp)
    return client.post(
        "/inbound/email/",
        data=raw,
        content_type="message/rfc822",
        headers={
            "X-Ledgerax-Recipients": recipients,
            "X-Ledgerax-Timestamp": stamp,
            "X-Ledgerax-Signature": sign(key, stamp, recipients, raw),
        },
    )


def test_endpoint_files_a_signed_mail(client, to):
    raw = mail([invoice()])
    assert post(client, raw, to).json() == {"companies": 1, "receipts": 1}
    assert post(client, raw, to).json() == {"companies": 0, "receipts": 0}
    assert Receipt.objects.count() == 1


def test_endpoint_takes_mail_above_djangos_form_limit(client, to):
    raw = mail([("scan.pdf", "application", "pdf", PDF + b"x" * 4_000_000)])
    assert post(client, raw, to).json()["receipts"] == 1


def test_endpoint_refuses_bad_or_old_signatures(client, to):
    raw = mail([invoice()])
    assert post(client, raw, to, key="guess").status_code == 403
    assert post(client, raw, to, stamp=time.time() // 1 - 3600).status_code == 403
    assert client.post("/inbound/email/", data=raw, content_type="x/y").status_code == 403
    assert client.get("/inbound/email/").status_code == 405
    assert not InboundEmail.objects.exists()


def test_endpoint_does_not_tell_that_an_address_is_unknown(client, to):
    answer = post(client, mail(), "receipts+acme-1k7q2mz@in.ledgerax.test")
    assert (answer.status_code, answer.json()) == (200, {"companies": 0, "receipts": 0})


def test_endpoint_is_closed_without_a_secret(client, to, settings):
    settings.LEDGERAX_INBOUND_EMAIL_SECRET = ""
    assert post(client, mail(), to, key="").status_code == 404


# --- Screens -----------------------------------------------------------------


def test_inbox_shows_the_address_and_the_source(client, books, to, ingest):
    ingest(mail([invoice()], sender="x@evil.test"), to)
    login(client, books["alice"], books["company"])
    page = client.get(reverse("receipts:inbox")).content.decode()
    assert to in page
    assert "Email-in" in page
    assert "Unknown sender" in page
    page = client.get(reverse("receipts:review", args=[Receipt.objects.get().pk])).content.decode()
    assert "x@evil.test" in page
    assert "not one of your users or contacts" in page


def test_address_page_and_new_address(client, books, to, ingest):
    ingest(mail(), to)
    login(client, books["alice"], books["company"])
    page = client.get(reverse("receipts:email")).content.decode()
    assert to in page
    assert "No receipt found in this mail" in page
    client.post(reverse("receipts:new_address"))
    assert ingest(mail([invoice()], message_id="<9@e>"), to) == []
    new = inbound.full_address(inbound.address_for(books["company"]))
    assert len(ingest(mail([invoice()], message_id="<9@e>"), new)) == 1


def test_readers_can_look_but_not_change(client, books, to):
    Membership.objects.filter(user=books["bob"]).update(role=Membership.Role.READ_ONLY)
    login(client, books["bob"], books["company"])
    page = client.get(reverse("receipts:email")).content.decode()
    assert to in page
    assert "Make a new address</button>" not in page
    assert client.post(reverse("receipts:new_address")).status_code == 403
    assert client.post(reverse("receipts:send_test")).status_code == 403


def test_test_button_runs_the_real_steps(client, books, to, django_capture_on_commit_callbacks):
    login(client, books["alice"], books["company"])
    with django_capture_on_commit_callbacks(execute=True):
        client.post(reverse("receipts:send_test"), {"unknown": "1"})
    record = InboundEmail.objects.get()
    assert record.is_test
    assert not record.known_sender
    assert record.receipts.get().supplier_name == "Kantoorplus B.V."
    assert [s["name"] for s in record.skipped] == ["logo.png"]


def test_no_test_tools_in_production(client, books, to, settings, tmp_path):
    settings.LEDGERAX_ENV = "prod"
    login(client, books["alice"], books["company"])
    assert client.post(reverse("receipts:send_test")).status_code == 404
    with pytest.raises(CommandError):
        call_command("ingest_email", str(tmp_path / "x.eml"), to=to)


def test_hidden_without_a_domain(client, books, settings):
    settings.LEDGERAX_INBOUND_EMAIL_DOMAIN = ""
    login(client, books["alice"], books["company"])
    assert "forward them by e-mail" not in client.get(reverse("receipts:inbox")).content.decode()
    assert client.get(reverse("receipts:email")).status_code == 404


def test_command_files_a_saved_mail(books, to, tmp_path, capsys):
    path = tmp_path / "mail.eml"
    path.write_bytes(sample_mail("alice@example.com", to, "KP-1"))
    call_command("ingest_email", str(path), to=to)
    assert "1 receipt(s), 1 skipped" in capsys.readouterr().out
    # Read before the command ends, without the background reader.
    assert Receipt.objects.get().status == Receipt.Status.TO_REVIEW
    with pytest.raises(CommandError):
        call_command("ingest_email", str(path), to=to)
