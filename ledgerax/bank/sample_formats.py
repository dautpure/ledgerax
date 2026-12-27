"""Write bank lines as a CAMT.053 or MT940 file (samples and demo data only).

Both formats carry the opening and closing balance, so an upload of these
files also shows the closing balance check.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable
from decimal import Decimal
from xml.etree.ElementTree import Element, SubElement, tostring

from ledgerax.bank.csv_import import ParsedLine
from ledgerax.core.money import ZERO

_CAMT = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"


def _add(parent: Element, path: str, text: str = "") -> Element:
    """Add nested elements below a node.

    Args:
        parent: Where to add them.
        path: Tag names separated by slashes; only the last one gets the text.
        text: Its text.

    Returns:
        The last element.
    """
    node = parent
    for name in path.split("/"):
        node = SubElement(node, name)
    node.text = text or None
    return node


def _amount(parent: Element, amount: Decimal) -> None:
    """Add ``Amt`` and ``CdtDbtInd`` to a balance or entry.

    Args:
        parent: The balance or entry.
        amount: Signed amount.
    """
    _add(parent, "Amt", f"{abs(amount):.2f}").set("Ccy", "EUR")
    _add(parent, "CdtDbtInd", "DBIT" if amount < 0 else "CRDT")


def camt053(lines: Iterable[ParsedLine], iban: str, opening: Decimal, closed: dt.date) -> bytes:
    """Write a CAMT.053 statement.

    Args:
        lines: The bank lines.
        iban: The account.
        opening: Balance before the first line.
        closed: Date of the closing balance.

    Returns:
        The XML file.
    """
    lines = sorted(lines, key=lambda ln: ln.date)
    root = Element("Document", xmlns=_CAMT)
    message = SubElement(root, "BkToCstmrStmt")
    _add(message, "GrpHdr/MsgId", f"STMT{closed:%Y%m%d}")
    stmt = SubElement(message, "Stmt")
    _add(stmt, "Id", f"{closed:%Y%m%d}")
    if iban:
        _add(stmt, "Acct/Id/IBAN", iban)
    closing = opening + sum((ln.amount for ln in lines), ZERO)
    start = lines[0].date if lines else closed
    for code, amount, date in (("OPBD", opening, start), ("CLBD", closing, closed)):
        balance = SubElement(stmt, "Bal")
        _add(balance, "Tp/CdOrPrtry/Cd", code)
        _amount(balance, amount)
        _add(balance, "Dt/Dt", f"{date:%Y-%m-%d}")
    for ln in lines:
        entry = SubElement(stmt, "Ntry")
        _amount(entry, ln.amount)
        _add(entry, "Sts", "BOOK")
        _add(entry, "BookgDt/Dt", f"{ln.date:%Y-%m-%d}")
        tx = _add(entry, "NtryDtls/TxDtls")
        _add(tx, "Refs/EndToEndId", ln.reference or "NOTPROVIDED")
        party = "Dbtr" if ln.amount > 0 else "Cdtr"
        parties = SubElement(tx, "RltdPties")
        _add(parties, f"{party}/Nm", ln.counterparty_name)
        if ln.counterparty_iban:
            _add(parties, f"{party}Acct/Id/IBAN", ln.counterparty_iban)
        _add(tx, "RmtInf/Ustrd", ln.description)
    return tostring(root, encoding="utf-8", xml_declaration=True)


def mt940(lines: Iterable[ParsedLine], iban: str, opening: Decimal, closed: dt.date) -> bytes:
    """Write an MT940 statement with structured ``:86:`` fields.

    Args:
        lines: The bank lines.
        iban: The account.
        opening: Balance before the first line.
        closed: Date of the closing balance.

    Returns:
        The text file.
    """
    lines = sorted(lines, key=lambda ln: ln.date)

    def balance(amount: Decimal, date: dt.date) -> str:
        """Write a balance field."""
        value = f"{abs(amount):.2f}".replace(".", ",")
        return f"{'D' if amount < 0 else 'C'}{date:%y%m%d}EUR{value}"

    start = lines[0].date if lines else closed
    out = [f":20:{closed:%Y%m%d}", f":25:{iban}", ":28C:1/1", f":60F:{balance(opening, start)}"]
    for ln in lines:
        value = f"{abs(ln.amount):.2f}".replace(".", ",")
        mark = "D" if ln.amount < 0 else "C"
        out.append(f":61:{ln.date:%y%m%d}{ln.date:%m%d}{mark}{value}NTRFNONREF")
        text = "".join(
            f"/{key}/{part}"
            for key, part in (
                ("EREF", ln.reference),
                ("IBAN", ln.counterparty_iban),
                ("NAME", ln.counterparty_name),
                ("REMI", ln.description),
            )
            if part
        )
        text = " ".join(text.split())
        rows = [text[i : i + 65] for i in range(0, len(text), 65)]
        out.append(":86:" + "\r\n".join(rows))
    closing = opening + sum((ln.amount for ln in lines), ZERO)
    out += [f":62F:{balance(closing, closed)}", "-"]
    return "\r\n".join(out).encode("utf-8")


#: Writer and file extension per format key.
FORMATS: dict[str, tuple[Callable[[Iterable[ParsedLine], str, Decimal, dt.date], bytes], str]] = {
    "camt": (camt053, ".xml"),
    "mt940": (mt940, ".940"),
}
