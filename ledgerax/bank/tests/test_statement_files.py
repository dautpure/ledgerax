"""Reading CAMT.053, MT940, zip files and CSV balances, and keeping the uploaded file."""

import datetime as dt
import io
import zipfile
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ledgerax.attachments.models import Attachment
from ledgerax.bank import services
from ledgerax.bank.csv_import import ParsedLine, StatementError
from ledgerax.bank.models import BankImport, BankTransaction
from ledgerax.bank.sample_formats import camt053, mt940
from ledgerax.bank.statement_files import read_statement

D = Decimal
IBAN = "NL91INGB0001234567"
DAY = dt.date(2026, 11, 20)
LINES = [
    ParsedLine(DAY, D("1149.50"), "Klant B.V.", "NL20RABO0123456789", "Factuur 2026-0001", "E2E-1"),
    ParsedLine(
        DAY + dt.timedelta(days=1), D("-12.95"), "ING Bank", "", "Kosten zakelijk betalingsverkeer"
    ),
]


@pytest.fixture
def owner(client, books):
    """Alice (owner of Acme Ops) signed in with Acme Ops active."""
    client.force_login(books["alice"])
    session = client.session
    session["active_company_id"] = books["company"].pk
    session.save()
    return client


@pytest.fixture
def account(books):
    """The first bank account of Acme Ops, with the IBAN used in the files."""
    found = services.default_bank_account(books["company"])
    found.iban = IBAN
    found.save()
    return found


@pytest.mark.parametrize("write", [camt053, mt940])
def test_standard_formats_read_back(write):
    st = read_statement(write(LINES, IBAN, D("100.00"), dt.date(2026, 11, 30)))
    assert [(ln.date, ln.amount) for ln in st.lines] == [(ln.date, ln.amount) for ln in LINES]
    first = st.lines[0]
    assert first.counterparty_name == "Klant B.V."
    assert first.counterparty_iban == "NL20RABO0123456789"
    assert first.description == "Factuur 2026-0001"
    assert first.reference == "E2E-1"
    assert first.own_iban == IBAN
    assert st.opening_balance == D("100.00")
    assert st.closing_balance == D("1236.55")
    assert st.closing_date == dt.date(2026, 11, 30)
    assert st.gap == 0


def _mt(info: str, entry: str = "2611201120C1149,50NTRFNONREF") -> bytes:
    """An MT940 file with one entry."""
    text = (
        f"{{1:F01INGBNL2A}}\r\n{{4:\r\n:20:X\r\n:25:{IBAN}EUR\r\n:28C:1/1\r\n"
        f":60F:C261119EUR0,00\r\n:61:{entry}\r\n:86:{info}\r\n:62F:C261120EUR1149,50\r\n-}}"
    )
    return text.encode()


@pytest.mark.parametrize(
    "info",
    [
        # ING: counterparty in one field
        "/EREF/E2E-1//CNTP/NL20RABO0123456789/RABONL2U/Klant B.V./Utrecht//\r\n"
        "/REMI/USTD//Factuur 2026-0001/",
        # Rabobank and ABN AMRO: a field each, wrapped at 65 characters
        "/TRTP/SEPA OVERBOEKING/IBAN/NL20RABO0123456789/BIC/RABONL2U/NAME/K\r\nlant B.V."
        "/REMI/Factuur 2026-0001/EREF/E2E-1",
        # ABN AMRO: labels
        "SEPA Overboeking IBAN: NL20RABO0123456789 BIC: RABONL2U Naam: Klant B.V. "
        "Omschrijving: Factuur 2026-0001 Kenmerk: E2E-1",
    ],
)
def test_mt940_description_styles(info):
    (line,) = read_statement(_mt(info)).lines
    assert line.counterparty_name == "Klant B.V."
    assert line.counterparty_iban == "NL20RABO0123456789"
    assert line.description == "Factuur 2026-0001"
    assert line.reference == "E2E-1"
    assert line.amount == D("1149.50")


def test_mt940_signs_and_new_year():
    (line,) = read_statement(_mt("x", "2601011231D10,00NTRFNONREF")).lines
    assert line.amount == D("-10.00") and line.date == dt.date(2025, 12, 31)
    (line,) = read_statement(_mt("x", "2611201120RC10,00NTRFNONREF")).lines
    assert line.amount == D("-10.00")
    (line,) = read_statement(_mt("x", "2611201120RD10,00NTRFNONREF")).lines
    assert line.amount == D("10.00")


def test_camt_batches_pending_entries_and_foreign_currency():
    good = camt053(LINES[:1], IBAN, D(0), DAY).decode()
    details = "<TxDtls>" + good.split("<TxDtls>")[1].split("</TxDtls>")[0] + "</TxDtls>"
    part = '<TxDtls><Amt Ccy="EUR">{}</Amt>'
    batch = details.replace("<TxDtls>", part.format("1000.00")) + details.replace(
        "<TxDtls>", part.format("149.50")
    )
    amounts = [ln.amount for ln in read_statement(good.replace(details, batch).encode()).lines]
    assert amounts == [D("1000.00"), D("149.50")]
    pending = read_statement(good.replace("BOOK", "PDNG").encode())
    assert pending.lines == [] and pending.gap == D("1149.50")
    with pytest.raises(StatementError, match="Only euro"):
        read_statement(good.replace('"EUR"', '"USD"').encode())


def test_zip_joins_daily_files_and_refuses_two_accounts():
    def pack(*files: bytes) -> bytes:
        """Zip some files."""
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for n, data in enumerate(files):
                z.writestr(f"{n}.xml", data)
        return out.getvalue()

    one = camt053(LINES[:1], IBAN, D(5), DAY)
    two = camt053(LINES[1:], IBAN, D("1154.50"), DAY + dt.timedelta(days=1))
    st = read_statement(pack(two, one))
    assert len(st.lines) == 2 and st.opening_balance == 5 and st.closing_balance == D("1141.55")
    assert st.gap == 0
    other = camt053(LINES[1:], "NL20RABO0123456789", D(0), DAY)
    with pytest.raises(StatementError, match="several accounts"):
        read_statement(pack(one, other))
    with pytest.raises(StatementError, match="no statements"):
        read_statement(pack())


@pytest.mark.parametrize(
    "data",
    [
        b"<html/>",
        b"<Document",
        b"PK\x03\x04nonsense",
        b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>',
        b":20:X\n:60F:C261119EUR0,00\n",
    ],
)
def test_unreadable_files_give_a_plain_message(data):
    with pytest.raises(StatementError):
        read_statement(data)


def test_csv_balance_column_is_used():
    head = "date,amount,counterparty,iban,description,reference,saldo\n"
    rows = "2026-11-20,100.00,A,,x,,600.00\n2026-11-21,-50.00,B,,y,,550.00\n"
    st = read_statement((head + rows).encode())
    assert st.opening_balance == 500 and st.closing_balance == 550 and st.gap == 0
    assert st.closing_date == dt.date(2026, 11, 21)


def test_same_lines_in_another_format_are_skipped(account):
    twice = [*LINES, LINES[1]]
    first = services.import_statement(account, camt053(LINES, IBAN, D(0), DAY), "a.xml")
    assert (first.new, first.duplicates) == (2, 0)
    # The MT940 file has the fee twice: only the second one is new.
    second = services.import_statement(account, mt940(twice, IBAN, D(0), DAY), "a.940")
    assert (second.new, second.duplicates) == (1, 2)
    assert BankTransaction.objects.count() == 3


def test_upload_keeps_the_file_and_delete_withdraws_it(owner, account):
    data = mt940(LINES, IBAN, D(0), DAY)
    r = owner.post(
        reverse("bank:upload"),
        {"bank_account": account.pk, "file": SimpleUploadedFile("nov.sta", data)},
    )
    assert r.status_code == 302, r.context["form"].errors
    upload = BankImport.objects.get()
    assert (upload.file_format, upload.closing_balance) == ("mt940", D("1136.55"))
    att = Attachment.objects.get(object_id=upload.pk)
    download = reverse("attachments:download", args=[att.pk])
    assert download in owner.get(reverse("bank:upload")).content.decode()
    r = owner.get(download)
    assert b"".join(r.streaming_content) == data if r.streaming else r.content == data
    owner.post(reverse("bank:upload_delete", args=[upload.pk]))
    assert not BankImport.objects.exists()
    att.refresh_from_db()
    assert att.removed_at is not None  # hidden, but the file stays for 7 years


def test_unknown_extension_and_missing_lines(account):
    whole = camt053(LINES, IBAN, D(0), DAY).decode()
    cut = whole.replace(whole[whole.rindex("<Ntry>") : whole.rindex("</Stmt>")], "")
    result = services.import_statement(account, cut.encode(), "export")
    assert result.gap == D("-12.95")
    assert Attachment.objects.get().name.endswith(".xml")
