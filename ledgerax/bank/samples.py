"""Sample bank statements built from a company's own open items (test environments only).

To try the upload and the Match buttons on staging you need CSV files whose
lines fit the books. :func:`build_samples` looks at what is still open for the
active company (invoices, credit notes, bills, expenses paid from the bank
and finalised VAT quarters) and writes payments for them in the export
layouts of ING, Rabobank, ABN AMRO, bunq and Knab. Each open item lands in
exactly one of the five files (always the same one), so uploading all of
them pays everything once. A few lines are deliberately hard: a part
payment, payments that only show the customer's name, bank charges,
interest, a transfer to savings, everyday costs with no bill (rent,
insurance, lease, software) and money from an unknown sender.

The same lines can be downloaded as CAMT.053 or MT940 instead
(:func:`sample_standard_file`). Nothing is written to the database; the files
are built on the fly. The screen only offers them where demo tools are on
(never in production).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import random
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from ledgerax.bank.csv_import import ParsedLine, normalise_iban
from ledgerax.bank.models import BankAccount, BankTransaction
from ledgerax.bank.reconcile import known_balance
from ledgerax.bank.sample_formats import FORMATS
from ledgerax.bank.services import bill_open_amount, invoice_open_amount, vat_open_amount
from ledgerax.books.models import VatPeriod
from ledgerax.core.money import ZERO
from ledgerax.purchases.models import Bill, Expense
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company

D = Decimal

#: Bank keys in file order, with display names.
BANKS: dict[str, str] = {
    "ing": "ING",
    "rabobank": "Rabobank",
    "abnamro": "ABN AMRO",
    "bunq": "bunq",
    "knab": "Knab",
}

#: Monthly charge per bank (description, amount).
_FEES = {
    "ing": ("Kosten zakelijk betalingsverkeer", D("-12.95")),
    "rabobank": ("Kosten Rabo BasisPakket Zakelijk", D("-14.50")),
    "abnamro": ("ABN AMRO Bank N.V. Basispakket Zakelijk", D("-9.75")),
    "bunq": ("bunq Business subscription", D("-13.99")),
    "knab": ("Knab Basis Rekening abonnement", D("-6.95")),
}

#: Counterparty IBAN of the Belastingdienst for VAT payments.
TAX_IBAN = "NL86INGB0002445588"


@dataclass
class SampleLine:
    """One line of a sample statement.

    Attributes:
        date: Booking date.
        amount: Positive for money in, negative for money out.
        name: Counterparty name.
        iban: Counterparty IBAN.
        description: Payment description.
        reference: Payment reference, if any.
        kind: Short code for the payment method (for the bank's code column).
        slot: Which bank file the payment goes in (stable per document).
    """

    date: dt.date
    amount: Decimal
    name: str
    iban: str = ""
    description: str = ""
    reference: str = ""
    kind: str = "transfer"
    slot: int = 0


@dataclass
class SampleSet:
    """Lines per bank, before they are written out.

    Attributes:
        lines: Bank key to its lines.
        covered: How many open documents the files pay.
    """

    lines: dict[str, list[SampleLine]] = field(default_factory=lambda: {b: [] for b in BANKS})
    covered: int = 0


def _iban_for(rng: random.Random, name: str) -> str:
    """Make up a stable-looking Dutch IBAN for a counterparty.

    Args:
        rng: Random source.
        name: Counterparty name (only to vary the bank code).

    Returns:
        E.g. ``NL12RABO0123456789``.
    """
    code = ("RABO", "INGB", "ABNA", "TRIO", "SNSB")[len(name) % 5]
    return f"NL{rng.randint(10, 99)}{code}0{rng.randint(100_000_000, 999_999_999)}"


def _day(rng: random.Random, start: dt.date, lo: int, hi: int, today: dt.date) -> dt.date:
    """Pick a payment date some days after a document date, but not after today.

    Args:
        rng: Random source.
        start: Document date.
        lo: Fewest days after it.
        hi: Most days after it.
        today: Latest allowed date.

    Returns:
        The date.
    """
    return min(start + dt.timedelta(days=rng.randint(lo, hi)), today)


def build_samples(company: Company, today: dt.date | None = None) -> SampleSet:
    """Work out sample payments for everything the company still has open.

    The same books give the same lines (the randomness is seeded with the
    company id), so downloading a file twice and uploading both adds nothing.

    Args:
        company: The active company.
        today: Latest date on the statements (defaults to today).

    Returns:
        Lines per bank.
    """
    today = today or dt.date.today()
    rng = random.Random(company.pk)  # noqa: S311 - made-up test data, not security
    items: list[SampleLine] = []
    invoices = Invoice.objects.filter(company=company, status=Invoice.Status.OPEN).select_related(
        "contact"
    )
    for i, inv in enumerate(invoices.order_by("issue_date", "id")):
        open_amount = invoice_open_amount(inv)
        if not open_amount:
            continue
        name = inv.contact.name
        iban = _iban_for(rng, name)
        if open_amount < 0:  # credit note: we refund the customer
            items.append(
                SampleLine(
                    _day(rng, inv.issue_date, 3, 14, today),
                    open_amount,
                    name,
                    iban,
                    f"Terugbetaling creditnota {inv.number}",
                    slot=inv.pk,
                )
            )
        elif i % 7 == 3 and open_amount > 100:  # part payment, rest still open
            part = (open_amount / 2).quantize(D("0.01"))
            items.append(
                SampleLine(
                    _day(rng, inv.issue_date, 10, 30, today),
                    part,
                    name,
                    iban,
                    f"Termijn 1 factuur {inv.number}",
                    slot=inv.pk,
                )
            )
        elif i % 4 == 2:  # customer forgot the invoice number
            items.append(
                SampleLine(
                    _day(rng, inv.issue_date, 7, 35, today),
                    open_amount,
                    name,
                    iban,
                    "Betaling openstaande post",
                    slot=inv.pk,
                )
            )
        else:
            items.append(
                SampleLine(
                    _day(rng, inv.issue_date, 7, 35, today),
                    open_amount,
                    name,
                    iban,
                    f"Factuur {inv.number}",
                    reference=inv.number,
                    slot=inv.pk,
                )
            )
    bills = Bill.objects.filter(company=company, status=Bill.Status.OPEN).select_related("contact")
    for bill in bills.order_by("bill_date", "id"):
        open_amount = bill_open_amount(bill)
        if open_amount:
            items.append(
                SampleLine(
                    _day(rng, bill.bill_date, 5, 25, today),
                    open_amount,
                    bill.contact.name,
                    _iban_for(rng, bill.contact.name),
                    f"Factuur {bill.supplier_reference}",
                    reference=bill.supplier_reference,
                    slot=bill.pk + 1,
                )
            )
    expenses = Expense.objects.filter(
        company=company,
        paid_from=Expense.PaidFrom.BANK,
        reversal_entry__isnull=True,
        bank_matches__isnull=True,
    )
    for exp in expenses.order_by("date", "id"):
        items.append(
            SampleLine(
                exp.date,
                -exp.gross_amount,
                exp.merchant,
                "",
                "Betaalautomaat",
                kind="card",
                slot=exp.pk + 2,
            )
        )
    periods = VatPeriod.objects.filter(company=company).exclude(status=VatPeriod.Status.OPEN)
    for period in periods.order_by("year", "quarter"):
        open_amount = vat_open_amount(period)
        if open_amount:
            items.append(
                SampleLine(
                    min(period.due_date - dt.timedelta(days=3), today),
                    open_amount,
                    "Belastingdienst",
                    TAX_IBAN,
                    f"Omzetbelasting {period}",
                    reference=f"{rng.randint(10**15, 10**16 - 1)}",
                    slot=period.pk + 3,
                )
            )

    items = _not_on_a_statement_yet(company, items)
    result = SampleSet(covered=len(items))
    keys = list(BANKS)
    for item in items:
        result.lines[keys[item.slot % len(keys)]].append(item)
    _add_extras(result, company, today)
    for lines in result.lines.values():
        lines.sort(key=lambda ln: ln.date)
    return result


def _not_on_a_statement_yet(company: Company, items: list[SampleLine]) -> list[SampleLine]:
    """Drop payments that an imported bank line already shows but nobody has linked yet.

    Each unlinked bank line "uses up" one sample payment of the same amount,
    so uploading the samples never pays a document twice.

    Args:
        company: The company.
        items: Candidate payments.

    Returns:
        The payments still missing from the bank.
    """
    waiting = Counter(
        BankTransaction.objects.filter(
            company=company, status=BankTransaction.Status.UNMATCHED
        ).values_list("amount", flat=True)
    )
    kept = []
    for item in items:
        if waiting[item.amount] > 0:
            waiting[item.amount] -= 1
            continue
        kept.append(item)
    return kept


def _add_extras(result: SampleSet, company: Company, today: dt.date) -> None:
    """Add this month's bank charges and a few lines no document explains.

    Args:
        result: The sample set to extend.
        company: The company (its name is used for the savings transfer).
        today: Latest date.
    """
    # Charges for this month only: earlier months are on the demo statement already.
    month = today.replace(day=1)
    for bank, (text, amount) in _FEES.items():
        result.lines[bank].append(SampleLine(month, amount, BANKS[bank], "", text, kind="fee"))
    week = today - dt.timedelta(days=4)
    result.lines["ing"].append(
        SampleLine(week, D("750.00"), "Onbekend B.V.", "NL27RABO0312456789", "Termijn 1")
    )
    result.lines["rabobank"].append(
        SampleLine(week, D("-2500.00"), company.name, "", "Naar spaarrekening")
    )
    result.lines["bunq"].append(
        SampleLine(month, D("3.12"), "bunq", "", "Rente over saldo", kind="interest")
    )
    result.lines["knab"].append(
        SampleLine(
            week, D("-49.00"), "KPN B.V.", "NL68ABNA0441234567", "Abonnement zakelijk mobiel"
        )
    )
    # Everyday costs with no bill in the books: book them to a ledger account (or make a rule).
    earlier = today - dt.timedelta(days=12)
    everyday = {
        "ing": ("Vastgoed Utrecht B.V.", "NL91ABNA0417164300", "Huur kantoor", D("-1250.00")),
        "rabobank": (
            "Hiscox",
            "NL20INGB0001234567",
            "Premie beroepsaansprakelijkheid",
            D("-86.40"),
        ),
        "abnamro": ("LeasePlan Nederland N.V.", "NL55RABO0123456789", "Leasetermijn", D("-545.00")),
        "bunq": ("Adobe Systems", "", "Creative Cloud abonnement", D("-71.39")),
        "knab": ("Belastingdienst", TAX_IBAN, "Teruggaaf voorlopige aanslag", D("312.00")),
    }
    for bank, (name, iban, text, amount) in everyday.items():
        result.lines[bank].append(SampleLine(earlier, amount, name, iban, text))


def _nl(amount: Decimal, sign: bool = True) -> str:
    """Write an amount the Dutch way: ``-1234,56``.

    Args:
        amount: The amount.
        sign: Keep the minus sign; False writes the absolute value.

    Returns:
        The text.
    """
    value = amount if sign else abs(amount)
    return f"{value:.2f}".replace(".", ",")


def _write(rows: list[list[str]], delimiter: str, quote_all: bool = True) -> str:
    """Write rows as CSV text.

    Args:
        rows: Header row first.
        delimiter: Separator.
        quote_all: Put quotes around every cell, like most bank exports.

    Returns:
        The CSV text.
    """
    out = io.StringIO()
    writer = csv.writer(
        out,
        delimiter=delimiter,
        quoting=csv.QUOTE_ALL if quote_all else csv.QUOTE_MINIMAL,
        lineterminator="\r\n",
    )
    writer.writerows(rows)
    return out.getvalue()


def _ing(lines: list[SampleLine], own: str) -> bytes:
    """ING business CSV: semicolons, ``Af Bij`` column, Windows-1252.

    Args:
        lines: Statement lines.
        own: Own IBAN.

    Returns:
        File bytes.
    """
    codes = {"card": ("BA", "Betaalautomaat"), "fee": ("DV", "Diversen")}
    rows = [
        [
            "Datum",
            "Naam / Omschrijving",
            "Rekening",
            "Tegenrekening",
            "Code",
            "Af Bij",
            "Bedrag (EUR)",
            "Mutatiesoort",
            "Mededelingen",
        ]
    ]
    for ln in lines:
        code, kind = codes.get(ln.kind, ("GT", "Online bankieren"))
        note = f"Naam: {ln.name} Omschrijving: {ln.description}"
        if ln.iban:
            note += f" IBAN: {ln.iban}"
        if ln.reference:
            note += f" Kenmerk: {ln.reference}"
        rows.append(
            [
                f"{ln.date:%Y%m%d}",
                ln.name,
                own,
                ln.iban,
                code,
                "Bij" if ln.amount > 0 else "Af",
                _nl(ln.amount, sign=False),
                kind,
                note,
            ]
        )
    return _write(rows, ";").encode("cp1252", errors="replace")


def _rabobank(lines: list[SampleLine], own: str) -> bytes:
    """Rabobank CSV: commas, signed amounts with a plus or minus.

    Args:
        lines: Statement lines.
        own: Own IBAN.

    Returns:
        File bytes.
    """
    rows = [
        [
            "IBAN/BBAN",
            "Munt",
            "BIC",
            "Volgnr",
            "Datum",
            "Rentedatum",
            "Bedrag",
            "Tegenrekening IBAN/BBAN",
            "Naam tegenpartij",
            "Code",
            "Betalingskenmerk",
            "Omschrijving-1",
            "Omschrijving-2",
        ]
    ]
    for n, ln in enumerate(lines, start=1):
        rows.append(
            [
                own,
                "EUR",
                "RABONL2U",
                f"{n:018d}",
                f"{ln.date:%Y-%m-%d}",
                f"{ln.date:%Y-%m-%d}",
                ("+" if ln.amount > 0 else "") + _nl(ln.amount),
                ln.iban,
                ln.name,
                {"card": "bc", "fee": "db"}.get(ln.kind, "tb"),
                ln.reference,
                ln.description,
                "",
            ]
        )
    return _write(rows, ",").encode("utf-8")


def _abnamro(lines: list[SampleLine], own: str) -> bytes:
    """ABN AMRO tab-separated export: counterparty details inside the description.

    Args:
        lines: Statement lines.
        own: Own IBAN.

    Returns:
        File bytes.
    """
    rows = [
        [
            "Rekeningnummer",
            "Muntsoort",
            "Transactiedatum",
            "Rentedatum",
            "Transactiebedrag",
            "Omschrijving",
        ]
    ]
    for ln in lines:
        if ln.kind == "card":
            text = f"BEA, Betaalpas {ln.name} {ln.description}"
        elif ln.kind == "fee":
            text = ln.description
        else:
            text = (
                f"SEPA Overboeking IBAN: {ln.iban or '-'} Naam: {ln.name} "
                f"Omschrijving: {ln.description}"
                + (f" Kenmerk: {ln.reference}" if ln.reference else "")
            )
        rows.append([own, "EUR", f"{ln.date:%Y%m%d}", f"{ln.date:%Y%m%d}", _nl(ln.amount), text])
    return _write(rows, "\t", quote_all=False).encode("utf-8")


def _bunq(lines: list[SampleLine], own: str) -> bytes:
    """Bunq CSV: semicolons, English headers, dates as yyyy-mm-dd.

    Args:
        lines: Statement lines.
        own: Own IBAN.

    Returns:
        File bytes.
    """
    rows = [["Date", "Interest Date", "Amount", "Account", "Counterparty", "Name", "Description"]]
    for ln in lines:
        rows.append(
            [
                f"{ln.date:%Y-%m-%d}",
                f"{ln.date:%Y-%m-%d}",
                f"{ln.amount:.2f}",
                own,
                ln.iban,
                ln.name,
                ln.description + (f" {ln.reference}" if ln.reference else ""),
            ]
        )
    return _write(rows, ";").encode("utf-8")


def _knab(lines: list[SampleLine], own: str) -> bytes:
    """Knab CSV: semicolons, unsigned amounts with a ``CreditDebet`` column.

    Args:
        lines: Statement lines.
        own: Own IBAN.

    Returns:
        File bytes.
    """
    rows = [
        [
            "Rekeningnummer",
            "Transactiedatum",
            "Valutacode",
            "CreditDebet",
            "Bedrag",
            "Tegenrekeningnummer",
            "Tegenrekeninghouder",
            "Valutadatum",
            "Betaalwijze",
            "Omschrijving",
            "Referentie",
        ]
    ]
    for ln in lines:
        rows.append(
            [
                own,
                f"{ln.date:%d-%m-%Y}",
                "EUR",
                "C" if ln.amount > 0 else "D",
                _nl(ln.amount, sign=False),
                ln.iban,
                ln.name,
                f"{ln.date:%d-%m-%Y}",
                {"card": "Betaalautomaat", "fee": "Kosten"}.get(ln.kind, "Overboeking"),
                ln.description,
                ln.reference,
            ]
        )
    return _write(rows, ";").encode("utf-8")


_WRITERS = {
    "ing": _ing,
    "rabobank": _rabobank,
    "abnamro": _abnamro,
    "bunq": _bunq,
    "knab": _knab,
}


def own_iban(bank: str, account: BankAccount | None) -> str:
    """The IBAN a sample file says it belongs to.

    Args:
        bank: Bank key.
        account: The bank account the file will be uploaded to, if chosen.

    Returns:
        The account's IBAN; empty if it has none, so the upload is accepted
        for any account (the column is left blank).
    """
    del bank  # every file uses the chosen account's IBAN
    if account is not None and account.iban:
        return normalise_iban(account.iban)
    return ""


def file_name(bank: str, company: Company, today: dt.date | None = None) -> str:
    """Name of a sample file, e.g. ``sample-ing-forcelocker-bv-20261205.csv``.

    Args:
        bank: Bank key.
        company: The company.
        today: Date in the name.

    Returns:
        The file name.
    """
    slug = "".join(c if c.isalnum() else "-" for c in company.name.lower()).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return f"sample-{bank}-{slug}-{(today or dt.date.today()):%Y%m%d}.csv"


def sample_file(
    company: Company, bank: str, account: BankAccount | None = None, today: dt.date | None = None
) -> bytes:
    """One bank's sample statement for a company.

    Args:
        company: The company.
        bank: One of :data:`BANKS`.
        account: The bank account it will be uploaded to (for the IBAN column).
        today: Latest date on the statement.

    Returns:
        The CSV file.

    Raises:
        KeyError: For an unknown bank.
    """
    lines = build_samples(company, today).lines[bank]
    return _WRITERS[bank](lines, own_iban(bank, account))


def sample_standard_file(
    company: Company,
    bank: str,
    file_format: str,
    account: BankAccount | None = None,
    today: dt.date | None = None,
) -> tuple[bytes, str]:
    """One bank's sample statement as CAMT.053 or MT940, with balances.

    The opening balance is what the uploaded statements add up to now, so
    download the next sample after uploading this one. Payments are dated on
    or after the last known closing balance: made-up lines before it would
    contradict that balance.

    Args:
        company: The company.
        bank: One of :data:`BANKS`.
        file_format: Key of :data:`~ledgerax.bank.sample_formats.FORMATS`.
        account: The bank account it will be uploaded to.
        today: Date of the closing balance.

    Returns:
        The file and its name.

    Raises:
        KeyError: For an unknown bank or format.
    """
    write, extension = FORMATS[file_format]
    today = today or dt.date.today()
    opening, start = known_balance(account) if account else (ZERO, None)
    today = max(today, start or today)
    lines = [
        ParsedLine(
            max(ln.date, start or ln.date),
            ln.amount,
            ln.name,
            ln.iban,
            ln.description,
            ln.reference,
        )
        for ln in build_samples(company, today).lines[bank]
    ]
    data = write(lines, own_iban(bank, account), opening, today)
    return data, file_name(bank, company, today).replace(".csv", extension)


def sample_zip(
    company: Company, account: BankAccount | None = None, today: dt.date | None = None
) -> bytes:
    """All five sample statements in one zip file.

    Args:
        company: The company.
        account: The bank account they will be uploaded to.
        today: Latest date on the statements.

    Returns:
        The zip file.
    """
    samples = build_samples(company, today)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for bank, writer in _WRITERS.items():
            zf.writestr(
                file_name(bank, company, today),
                writer(samples.lines[bank], own_iban(bank, account)),
            )
    return out.getvalue()
