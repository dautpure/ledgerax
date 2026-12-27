"""Read a bank statement in any format Ledgerax knows: CSV, CAMT.053, MT940, or a zip of those.

CAMT.053 (ISO 20022 XML) and MT940 (SWIFT text) are standards every Dutch
business bank exports. Besides the lines they carry the opening and closing
balance, which lets Ledgerax check that no line is missing. Some banks add a
balance column to their CSV; that is used the same way.

:func:`read_statement` looks at the content, not at the file name. Parsing
never touches the database.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import pairwise
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from ledgerax.bank.csv_import import (
    ParsedLine,
    StatementError,
    looks_like_iban,
    normalise_iban,
    parse_amount,
    parse_csv_statement,
)
from ledgerax.core.money import ZERO

#: File extensions the upload form accepts.
EXTENSIONS = (".csv", ".txt", ".xml", ".940", ".sta", ".swi", ".mt940", ".zip")
#: Most files read from one zip, and their total size unpacked.
MAX_ZIP_FILES = 400
MAX_ZIP_BYTES = 40 * 1024 * 1024


@dataclass(frozen=True)
class Statement:
    """What was read from one file.

    Attributes:
        format: ``csv``, ``camt`` or ``mt940``.
        lines: The statement lines.
        opening_balance: Balance before the first line, if the file has it.
        closing_balance: Balance after the last line, if the file has it.
        closing_date: Date of the closing balance.
    """

    format: str
    lines: list[ParsedLine]
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    closing_date: dt.date | None = None

    @property
    def gap(self) -> Decimal:
        """What the lines in the file fall short of its own balances (zero when complete)."""
        if self.opening_balance is None or self.closing_balance is None:
            return ZERO
        moved = sum((ln.amount for ln in self.lines), ZERO)
        return self.closing_balance - self.opening_balance - moved


def read_statement(data: bytes) -> Statement:
    """Read a statement file, whatever its format.

    Args:
        data: The file's bytes.

    Returns:
        The statement.

    Raises:
        StatementError: If the file isn't a statement we can read.
    """
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return _read_zip(data)
    head = data.lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"<") or data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return parse_camt(data)
    if re.search(rb"^:20:", data, re.M) and re.search(rb"^:60[FM]:", data, re.M):
        return parse_mt940(data)
    lines, opening, closing, date = parse_csv_statement(data)
    return Statement("csv", lines, opening, closing, date)


def _join(parts: list[Statement]) -> Statement:
    """Join consecutive statements (one per day, for instance) into one.

    Args:
        parts: At least one statement, all of the same format.

    Returns:
        All lines, from the earliest opening to the latest closing balance.

    Raises:
        StatementError: If the statements belong to different accounts.
    """
    ibans = {ln.own_iban for p in parts for ln in p.lines if ln.own_iban}
    if len(ibans) > 1:
        raise StatementError(
            f"This file has statements of several accounts ({', '.join(sorted(ibans))}). "
            "Export one account at a time."
        )
    # A stable sort keeps the file order for several statements of one day.
    dated = sorted(
        (p for p in parts if p.closing_date), key=lambda p: p.closing_date or dt.date.min
    )
    chained = len(dated) == len(parts) and all(
        a.closing_balance == b.opening_balance for a, b in pairwise(dated)
    )
    ordered = dated if len(dated) == len(parts) else parts
    return Statement(
        parts[0].format,
        [ln for p in ordered for ln in p.lines],
        # When days are missing in between, only the closing balance means something.
        ordered[0].opening_balance if chained else None,
        dated[-1].closing_balance if dated else None,
        dated[-1].closing_date if dated else None,
    )


def _read_zip(data: bytes) -> Statement:
    """Read every statement in a zip file (some banks pack one file per day).

    Args:
        data: The zip file.

    Returns:
        The statements joined.

    Raises:
        StatementError: If the zip is damaged, too large, or mixes formats.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [
                m
                for m in archive.infolist()
                if not m.is_dir()
                and m.filename.lower().endswith(EXTENSIONS)
                and not m.filename.startswith("__MACOSX")
                and not m.filename.lower().endswith(".zip")
            ]
            if not members:
                raise StatementError("The zip file has no statements in it.")
            if len(members) > MAX_ZIP_FILES or sum(m.file_size for m in members) > MAX_ZIP_BYTES:
                raise StatementError("The zip file is too large. Export a shorter period.")
            parts = [
                read_statement(archive.read(m)) for m in sorted(members, key=lambda m: m.filename)
            ]
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise StatementError("The zip file can't be opened. Unpack it and try again.") from exc
    if len({p.format for p in parts}) > 1:
        raise StatementError("The zip file mixes formats. Upload CSV, CAMT or MT940 on its own.")
    return _join(parts)


# --- CAMT.053 -------------------------------------------------------------------


def _name(node: Element) -> str:
    """Tag name without its namespace (banks use several CAMT versions).

    Args:
        node: An XML element.

    Returns:
        The local name.
    """
    return node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""


def _all(node: Element | None, path: str) -> Iterator[Element]:
    """Elements at a path of local names.

    Args:
        node: Where to start.
        path: Names separated by slashes.

    Yields:
        The matching elements.
    """
    if node is None:
        return
    first, _, rest = path.partition("/")
    for child in node:
        if _name(child) == first:
            if rest:
                yield from _all(child, rest)
            else:
                yield child


def _first(node: Element | None, *paths: str) -> str:
    """Text at the first path that has any.

    Args:
        node: Where to start.
        *paths: Paths to try in order.

    Returns:
        The text with single spaces, or an empty string.
    """
    for path in paths:
        for found in _all(node, path):
            text = " ".join((found.text or "").split())
            if text:
                return text
    return ""


def _iso_date(value: str) -> dt.date:
    """Read the date part of an ISO date or date-time.

    Args:
        value: E.g. ``2026-11-05`` or ``2026-11-05T00:00:00+01:00``.

    Returns:
        The date.

    Raises:
        StatementError: If it isn't one.
    """
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError as exc:
        raise StatementError(f"'{value}' is not a date.") from exc


def _camt_amount(node: Element) -> Decimal:
    """Signed amount of a balance or entry.

    Args:
        node: An element with ``Amt`` and ``CdtDbtInd``.

    Returns:
        Positive for credit, negative for debit.

    Raises:
        StatementError: For another currency than the euro, or no amount.
    """
    amt = next(_all(node, "Amt"), None)
    if amt is None:
        raise StatementError("An entry has no amount.")
    if amt.get("Ccy", "EUR") != "EUR":
        raise StatementError(
            f"This account is in {amt.get('Ccy')}. Only euro accounts can be read."
        )
    value = parse_amount(amt.text or "")
    return -value if _first(node, "CdtDbtInd") == "DBIT" else value


def _camt_line(entry: Element, tx: Element | None, amount: Decimal, own: str) -> ParsedLine:
    """Build a line from a CAMT entry, or from one transaction of a batch.

    Args:
        entry: The ``Ntry`` element.
        tx: Its ``TxDtls`` element, if any.
        amount: Signed amount.
        own: The statement's IBAN.

    Returns:
        The line.
    """
    other = "Dbtr" if amount > 0 else "Cdtr"
    date = _first(entry, "BookgDt/Dt", "BookgDt/DtTm", "ValDt/Dt", "ValDt/DtTm")
    parties = f"RltdPties/{other}"
    iban = normalise_iban(_first(tx, f"{parties}Acct/Id/IBAN"))
    remittance = " ".join(
        t for t in (" ".join((n.text or "").split()) for n in _all(tx, "RmtInf/Ustrd")) if t
    )
    end_to_end = _first(tx, "Refs/EndToEndId")
    return ParsedLine(
        date=_iso_date(date),
        amount=amount,
        counterparty_name=_first(
            tx, f"{parties}/Nm", f"{parties}/Pty/Nm", f"RltdPties/Ultmt{other}/Nm"
        )[:200],
        counterparty_iban=iban if looks_like_iban(iban) else "",
        description=(remittance or _first(tx, "AddtlTxInf") or _first(entry, "AddtlNtryInf"))[:500],
        reference=(
            _first(tx, "RmtInf/Strd/CdtrRefInf/Ref")
            or (end_to_end if end_to_end != "NOTPROVIDED" else "")
        )[:100],
        own_iban=own,
    )


def _camt_entry(entry: Element, own: str) -> list[ParsedLine]:
    """Lines of one CAMT entry: one, or one per payment when the bank lists a batch.

    Args:
        entry: The ``Ntry`` element.
        own: The statement's IBAN.

    Returns:
        The lines; none for an entry that isn't booked yet or is zero.
    """
    if _first(entry, "Sts/Cd", "Sts") in {"PDNG", "INFO", "FUTR"}:
        return []
    total = _camt_amount(entry)
    if not total:
        return []
    details = list(_all(entry, "NtryDtls/TxDtls"))
    if len(details) > 1:
        sign = 1 if total > 0 else -1
        amounts = [_first(t, "Amt", "AmtDtls/TxAmt/Amt") for t in details]
        if all(amounts):
            values = [sign * parse_amount(a) for a in amounts]
            if sum(values, ZERO) == total and all(values):
                return [_camt_line(entry, t, v, own) for t, v in zip(details, values, strict=True)]
    return [_camt_line(entry, details[0] if len(details) == 1 else None, total, own)]


def parse_camt(data: bytes) -> Statement:
    """Read a CAMT.053 file (any version, one or more statements of one account).

    Args:
        data: The XML file.

    Returns:
        The statement.

    Raises:
        StatementError: If it isn't a CAMT.053 file or an entry can't be read.
    """
    try:
        root = ElementTree.fromstring(data)
    except (ParseError, DefusedXmlException, ValueError, LookupError) as exc:
        raise StatementError("The XML file is damaged. Download it again.") from exc
    statements = list(_all(root, "BkToCstmrStmt/Stmt"))
    if not statements:
        raise StatementError(
            "This XML file isn't a bank statement. Choose CAMT.053 when you export it."
        )
    parts = []
    for stmt in statements:
        own = normalise_iban(_first(stmt, "Acct/Id/IBAN"))
        balances: dict[str, tuple[Decimal, dt.date]] = {}
        for bal in _all(stmt, "Bal"):
            code = _first(bal, "Tp/CdOrPrtry/Cd")
            if code in {"OPBD", "PRCD", "CLBD"}:
                balances[code] = (_camt_amount(bal), _iso_date(_first(bal, "Dt/Dt", "Dt/DtTm")))
        opening = balances.get("OPBD") or balances.get("PRCD")
        closing = balances.get("CLBD")
        parts.append(
            Statement(
                "camt",
                [ln for entry in _all(stmt, "Ntry") for ln in _camt_entry(entry, own)],
                opening[0] if opening else None,
                closing[0] if closing else None,
                closing[1] if closing else None,
            )
        )
    return _join(parts)


# --- MT940 ----------------------------------------------------------------------

_TAG = re.compile(r"^:(\d{2}[A-Z]?):", re.M)
_BALANCE = re.compile(r"^([CD])(\d{6})([A-Z]{3})([\d,]+)")
_ENTRY = re.compile(r"^(\d{6})(\d{4})?(R?[CD])([A-Z])?([\d,]+)([A-Z][A-Z0-9]{3})?(.*)", re.S)
_OWN = re.compile(r"[A-Z]{2}\d{2}[A-Z]{4}\d{10}|[A-Z]{2}\d{2}[A-Z0-9]{8,30}")
#: Field names banks use inside ``:86:``, e.g. ``/NAME/Klant B.V./REMI/Factuur 1``.
_FIELD = re.compile(
    r"/(TRTP|TRCD|IBAN|BIC|NAME|REMI|EREF|CNTP|ORDP|BENM|ADDR|ISDT|CSID|MARF|PREF|RTRN|PURP|"
    r"ULTB|ULTD|ULTC|SVCL|INIT|OCMT|CHGS|BUSP|CREF|SWOC|ID)/"
)
_LABEL = re.compile(
    r"\b(IBAN|BIC|Naam|Name|Omschrijving|Description|Kenmerk|Machtiging|Incassant)\s*:\s*", re.I
)


def _mt_date(yymmdd: str) -> dt.date:
    """Read a SWIFT date.

    Args:
        yymmdd: Six digits.

    Returns:
        The date.

    Raises:
        StatementError: If it isn't one.
    """
    try:
        return dt.date(2000 + int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:]))
    except ValueError as exc:
        raise StatementError(f"'{yymmdd}' is not a date.") from exc


def _mt_balance(text: str) -> tuple[Decimal, dt.date]:
    """Read a ``:60F:`` or ``:62F:`` balance.

    Args:
        text: E.g. ``C261120EUR1234,56``.

    Returns:
        Signed amount and date.

    Raises:
        StatementError: If it can't be read or isn't in euros.
    """
    m = _BALANCE.match(text)
    if not m:
        raise StatementError("A balance in the MT940 file can't be read.")
    if m[3] != "EUR":
        raise StatementError(f"This account is in {m[3]}. Only euro accounts can be read.")
    value = parse_amount(m[4])
    return (value if m[1] == "C" else -value), _mt_date(m[2])


def _details(text: str) -> dict[str, str]:
    """Pick name, IBAN, description and reference out of a ``:86:`` field.

    Args:
        text: The field with line breaks removed.

    Returns:
        A dict with ``name``, ``iban``, ``description`` and ``reference``.
    """
    pieces = _FIELD.split(text)
    out = {"name": "", "iban": "", "description": "", "reference": ""}
    if len(pieces) > 2:
        found: dict[str, str] = {}
        for key, value in zip(pieces[1::2], pieces[2::2], strict=False):
            found.setdefault(key, value.strip())
        if "CNTP" in found:  # ING: /CNTP/<iban>/<bic>/<name>/<city>/
            parts = [*found["CNTP"].split("/"), "", "", ""]
            out["iban"], out["name"] = parts[0], parts[2]
        out["name"] = out["name"] or found.get("NAME", "")
        out["iban"] = out["iban"] or found.get("IBAN", "")
        remi = found.get("REMI", "")
        for prefix in ("USTD//", "STRD/CUR/", "STRD/"):  # ING marks (un)structured text
            remi = remi.removeprefix(prefix)
        out["description"] = remi or found.get("TRTP", "")
        reference = found.get("EREF", "")
        out["reference"] = "" if reference.strip("/") == "NOTPROVIDED" else reference
    else:
        labels = _LABEL.split(text)
        found = {k.lower(): v.strip() for k, v in zip(labels[1::2], labels[2::2], strict=False)}
        out["name"] = found.get("naam") or found.get("name", "")
        out["iban"] = found.get("iban", "").split(" ")[0]
        out["description"] = found.get("omschrijving") or found.get("description") or text
        out["reference"] = found.get("kenmerk", "")
    return {k: " ".join(v.strip("/ ").split()) for k, v in out.items()}


def _mt_line(entry: str, info: str, own: str) -> ParsedLine | None:
    """Build a line from a ``:61:`` field and the ``:86:`` field after it.

    Args:
        entry: The ``:61:`` text.
        info: The ``:86:`` text, if any.
        own: The statement's IBAN.

    Returns:
        The line, or None for a zero amount.

    Raises:
        StatementError: If the entry can't be read.
    """
    m = _ENTRY.match(entry)
    if not m:
        raise StatementError(f"This MT940 entry can't be read: {entry[:40]}")
    date = _mt_date(m[1])
    if m[2]:  # booking date without a year; it may fall just across New Year
        booked = _mt_date(m[1][:2] + m[2])
        if abs((booked - date).days) > 180:
            booked = _mt_date(f"{(date.year + (1 if booked < date else -1)) % 100:02d}{m[2]}")
        date = booked
    amount = parse_amount(m[5])
    if m[3] in {"D", "RC"}:  # RC takes back a credit, RD takes back a debit
        amount = -amount
    if not amount:
        return None
    # Banks wrap the text at 65 characters, also in the middle of a word.
    info = "".join(ln if len(ln) >= 64 else ln.rstrip() for ln in info.splitlines())
    d = _details(info)
    iban = normalise_iban(d["iban"])
    reference = d["reference"]
    if not reference:
        reference = m[7].split("\n")[0].split("//")[0].strip()
        reference = "" if reference in {"NONREF", "EREF", "NOTPROVIDED"} else reference
    return ParsedLine(
        date=date,
        amount=amount,
        counterparty_name=d["name"][:200],
        counterparty_iban=iban if looks_like_iban(iban) else "",
        description=d["description"][:500],
        reference=reference[:100],
        own_iban=own,
    )


def parse_mt940(data: bytes) -> Statement:
    """Read an MT940 file (one or more statements of one account).

    Args:
        data: The text file.

    Returns:
        The statement.

    Raises:
        StatementError: If a field can't be read.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(
        ln for ln in text.split("\n") if ln.strip() != "-" and not ln.startswith(("{", "-}"))
    )
    pieces = _TAG.split(text)
    parts: list[Statement] = []
    current = Statement("mt940", [])
    own, pending = "", None
    lines: list[ParsedLine] = []

    def flush(info: str = "") -> None:
        """Store the entry that was waiting for its ``:86:`` text."""
        nonlocal pending
        if pending is not None:
            line = _mt_line(pending, info, own)
            if line is not None:
                lines.append(line)
        pending = None

    for tag, raw in zip(pieces[1::2], pieces[2::2], strict=False):
        value = raw.strip("\n")
        if tag == "86":
            flush(value)  # an :86: after :62F: is about the whole statement: nothing pending
            continue
        flush()
        if tag == "25":
            m = _OWN.search(value.replace(" ", ""))
            own = m[0].removesuffix("EUR") if m else ""
        elif tag in {"60F", "60M"}:
            lines = []
            current = replace(Statement("mt940", []), opening_balance=_mt_balance(value)[0])
        elif tag == "61":
            pending = value
        elif tag in {"62F", "62M"}:
            closing, date = _mt_balance(value)
            parts.append(replace(current, lines=lines, closing_balance=closing, closing_date=date))
            lines = []
    if not parts:
        raise StatementError("The MT940 file has no closing balance. Download it again.")
    return _join(parts)
