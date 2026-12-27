"""Read bank statement CSV files from Dutch banks.

Recognises the CSV exports of ING, Rabobank, ABN AMRO (CSV variant), bunq
and Knab by their column names, plus Ledgerax's own simple layout (see
:data:`TEMPLATE_HEADER`). Separators (comma, semicolon, tab), Dutch and
English number formats and common date formats are detected automatically.

Parsing never touches the database; :func:`ledgerax.bank.services.import_statement`
stores the result.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from ledgerax.core.money import money

#: Header of the simple CSV layout offered as a download on the import screen.
TEMPLATE_HEADER = [
    "Date",
    "Amount",
    "Counterparty name",
    "Counterparty IBAN",
    "Description",
    "Reference",
]

#: Column names (lower case) per field, in order of preference.
ALIASES: dict[str, tuple[str, ...]] = {
    "date": (
        "date",
        "datum",
        "boekdatum",
        "transactiedatum",
        "booking date",
        "transaction date",
        "valutadatum",
    ),
    "amount": (
        "amount",
        "bedrag",
        "bedrag (eur)",
        "amount (eur)",
        "transactiebedrag",
        "bedrag eur",
    ),
    "direction": (
        "af bij",
        "af/bij",
        "creditdebet",
        "credit/debet",
        "debet/credit",
        "debit/credit",
        "credit/debit",
        "d/c",
    ),
    "debit": ("debit", "debet", "af"),
    "credit": ("credit", "bij"),
    "name": (
        "counterparty name",
        "naam tegenpartij",
        "naam / omschrijving",
        "naam/omschrijving",
        "tegenpartij",
        "tegenrekeninghouder",
        "naam",
        "name",
        "payee",
        "beneficiary",
    ),
    "iban": (
        "counterparty iban",
        "tegenrekening iban/bban",
        "tegenrekening",
        "tegenrekeningnummer",
        "iban tegenpartij",
        "counterparty account",
        "counterparty",
    ),
    "description": (
        "description",
        "omschrijving",
        "mededelingen",
        "omschrijving-1",
        "omschrijving-2",
        "omschrijving-3",
        "remittance information",
        "details",
        "memo",
        "transactieomschrijving",
    ),
    "reference": (
        "reference",
        "betalingskenmerk",
        "end-to-end id",
        "end to end id",
        "kenmerk",
        "referentie",
        "transaction id",
        "volgnr",
    ),
    "balance": (
        "saldo na mutatie",
        "saldo na trn",
        "saldo na transactie",
        "resulting balance",
        "balance after transaction",
        "balance",
        "saldo",
    ),
    "own_iban": ("iban/bban", "rekening", "rekeningnummer", "account", "iban", "own iban"),
}

_DATE_FORMATS = ("%Y%m%d", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d-%m-%y")
_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{8,30}$")


class StatementError(ValueError):
    """The file can't be read as a bank statement; the message says why."""


@dataclass(frozen=True)
class ParsedLine:
    """One statement line read from the file.

    Attributes:
        date: Booking date.
        amount: Positive for money in, negative for money out.
        counterparty_name: Other party's name.
        counterparty_iban: Other party's account.
        description: Payment description.
        reference: Reference, if any.
        own_iban: The account the statement belongs to, if the file says.
    """

    date: dt.date
    amount: Decimal
    counterparty_name: str = ""
    counterparty_iban: str = ""
    description: str = ""
    reference: str = ""
    own_iban: str = ""


def normalise_iban(value: str) -> str:
    """Upper-case an IBAN and drop spaces.

    Args:
        value: An IBAN as typed or exported.

    Returns:
        The compact form, e.g. ``NL91ABNA0417164300``.
    """
    return re.sub(r"\s+", "", value or "").upper()


def looks_like_iban(value: str) -> bool:
    """Tell whether a value has the shape of an IBAN.

    Args:
        value: Any text.

    Returns:
        True for e.g. ``NL91 ABNA 0417 1643 00``.
    """
    return bool(_IBAN.match(normalise_iban(value)))


def parse_amount(value: str) -> Decimal:
    """Read an amount in Dutch (``-1.234,56``) or English (``-1,234.56``) notation.

    Args:
        value: The cell text, possibly with a currency sign.

    Returns:
        The amount rounded to cents.

    Raises:
        StatementError: If it isn't a number.
    """
    text = re.sub(r"[€\s]|EUR", "", value or "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return money(Decimal(text))
    except (InvalidOperation, ValueError) as exc:
        raise StatementError(f"'{value}' is not an amount.") from exc


def parse_date(value: str) -> dt.date:
    """Read a date in one of the formats banks use.

    Args:
        value: E.g. ``20261105``, ``2026-11-05`` or ``05-11-2026``.

    Returns:
        The date.

    Raises:
        StatementError: If no known format fits.
    """
    text = (value or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise StatementError(f"'{value}' is not a date.")


def _decode(data: bytes) -> str:
    """Decode file bytes: UTF-8 (with or without BOM), else Windows-1252.

    Args:
        data: The uploaded file.

    Returns:
        The text.
    """
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _dialect(text: str) -> str:
    """Pick the separator used in the header line.

    Args:
        text: The file text.

    Returns:
        ``,``, ``;`` or a tab.
    """
    first = text.splitlines()[0] if text else ""
    return max((",", ";", "\t"), key=first.count)


def _columns(header: list[str]) -> dict[str, list[int]]:
    """Map fields to column positions using :data:`ALIASES`.

    Args:
        header: The header cells.

    Returns:
        ``{field: [column index, ...]}``; description may use several columns.
    """
    names = [h.strip().strip('"').lower() for h in header]
    found: dict[str, list[int]] = {}
    used: set[int] = set()
    for fld in (
        "date",
        "amount",
        "direction",
        "name",
        "iban",
        "reference",
        "own_iban",
        "balance",
        "debit",
        "credit",
    ):
        for alias in ALIASES[fld]:
            if alias in names and names.index(alias) not in used:
                idx = names.index(alias)
                found[fld] = [idx]
                used.add(idx)
                break
    desc = [i for i, n in enumerate(names) if n in ALIASES["description"] and i not in used]
    if desc:
        found["description"] = desc
    return found


def _cell(row: list[str], cols: dict[str, list[int]], fld: str) -> str:
    """The text of a field in a row (several columns joined by spaces).

    Args:
        row: The row cells.
        cols: Column map from :func:`_columns`.
        fld: Field name.

    Returns:
        The text, stripped; empty if the column is absent.
    """
    parts = [row[i].strip() for i in cols.get(fld, []) if i < len(row) and row[i].strip()]
    return " ".join(parts)


def _amount(row: list[str], cols: dict[str, list[int]]) -> Decimal:
    """The signed amount of a row, using a sign column or debit/credit columns if present.

    Args:
        row: The row cells.
        cols: Column map.

    Returns:
        Positive for money in, negative for money out.

    Raises:
        StatementError: If the row has no amount.
    """
    if "amount" in cols:
        amount = parse_amount(_cell(row, cols, "amount"))
        sign = _cell(row, cols, "direction").lower()
        if sign in {"af", "d", "debit", "debet"}:
            return -abs(amount)
        if sign in {"bij", "c", "credit"}:
            return abs(amount)
        return amount
    if "debit" in cols or "credit" in cols:
        debit = _cell(row, cols, "debit")
        credit = _cell(row, cols, "credit")
        return (parse_amount(credit) if credit else Decimal(0)) - (
            abs(parse_amount(debit)) if debit else Decimal(0)
        )
    raise StatementError("No amount column found.")


def _file_balances(
    rows: list[tuple[dt.date, Decimal, Decimal | None]],
) -> tuple[Decimal | None, Decimal | None, dt.date | None]:
    """Opening and closing balance from a "balance after" column.

    Banks list the newest line first or last; the order in which the balances
    add up tells which. When they add up in neither order (a filtered export,
    for example) there is no balance to trust.

    Args:
        rows: Date, amount and balance after it, in file order.

    Returns:
        ``(opening, closing, closing date)``, or three times None.
    """
    for order in (rows, rows[::-1]):
        chain = [(d, a, b) for d, a, b in order if b is not None]
        if not chain or len(chain) != len(rows) or chain[0][0] > chain[-1][0]:
            continue
        if all(before[2] + after[1] == after[2] for before, after in pairwise(chain)):
            return chain[0][2] - chain[0][1], chain[-1][2], chain[-1][0]
    return None, None, None


def parse_csv(data: bytes) -> list[ParsedLine]:
    """Read the lines of a bank statement CSV file.

    Args:
        data: The uploaded file's bytes.

    Returns:
        The lines in file order (see :func:`parse_csv_statement`).
    """
    return parse_csv_statement(data)[0]


def parse_csv_statement(
    data: bytes,
) -> tuple[list[ParsedLine], Decimal | None, Decimal | None, dt.date | None]:
    """Read a bank statement CSV file, with its balances if it has a balance column.

    Args:
        data: The uploaded file's bytes.

    Returns:
        The lines in file order (a zero amount is skipped), the opening
        balance, the closing balance and the closing date.

    Raises:
        StatementError: If the file has no header with at least a date and an
            amount column, or a line can't be read (the message names the line).
    """
    text = _decode(data).strip()
    if not text:
        raise StatementError("The file is empty.")
    rows = list(csv.reader(io.StringIO(text), delimiter=_dialect(text)))
    cols = _columns(rows[0])
    if "date" not in cols or not ({"amount", "debit", "credit"} & set(cols)):
        raise StatementError(
            "Could not find the date and amount columns. Use your bank's CSV export, "
            "or the Ledgerax template with the columns: " + ", ".join(TEMPLATE_HEADER) + "."
        )
    out: list[ParsedLine] = []
    balances: list[tuple[dt.date, Decimal, Decimal | None]] = []
    for number, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        try:
            date = parse_date(_cell(row, cols, "date"))
            amount = _amount(row, cols)
        except StatementError as exc:
            raise StatementError(f"Line {number}: {exc}") from exc
        if not amount:
            continue
        try:
            balance = parse_amount(_cell(row, cols, "balance"))
        except StatementError:
            balance = None
        balances.append((date, amount, balance))
        name = _cell(row, cols, "name")
        iban = _cell(row, cols, "iban")
        if iban and not looks_like_iban(iban) and not name:
            name, iban = iban, ""  # a "Counterparty" column holding names
        out.append(
            ParsedLine(
                date=date,
                amount=amount,
                counterparty_name=name[:200],
                counterparty_iban=normalise_iban(iban)[:34] if looks_like_iban(iban) else "",
                description=_cell(row, cols, "description")[:500],
                reference=_cell(row, cols, "reference")[:100],
                own_iban=normalise_iban(_cell(row, cols, "own_iban")),
            )
        )
    return out, *_file_balances(balances)


def fingerprints(lines: list[ParsedLine]) -> list[str]:
    """A stable identity per line, so a re-uploaded statement adds nothing twice.

    Identical lines in one file (two equal coffees on one day) get a running
    number, so both are kept the first time and both are skipped the second.

    Args:
        lines: Parsed lines in file order.

    Returns:
        One hex digest per line.
    """
    seen: dict[tuple[str, ...], int] = {}
    out = []
    for ln in lines:
        key = (
            ln.date.isoformat(),
            str(ln.amount),
            ln.counterparty_iban,
            ln.counterparty_name.lower(),
            ln.description.lower(),
            ln.reference,
        )
        seen[key] = seen.get(key, 0) + 1
        raw = "|".join([*key, str(seen[key])])
        out.append(hashlib.sha256(raw.encode()).hexdigest())
    return out
