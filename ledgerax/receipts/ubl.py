"""Read e-invoices (UBL 2.1 / Peppol BIS / NLCIUS) exactly, without AI.

An e-invoice is structured data: supplier, number, dates, amounts and VAT
per rate are all fields, so reading one is free and exact. It arrives as an
``.xml`` file, or embedded in a PDF (as many Dutch packages send it). Only the
fields Ledgerax books are read; anything else is ignored.
"""

from __future__ import annotations

import re
import zlib
from decimal import Decimal
from xml.etree.ElementTree import Element

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from ledgerax.receipts.extraction import Extraction, ReadLine, to_date, to_decimal

#: UBL namespaces.
NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
#: Root elements we accept.
ROOTS = (
    "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice",
    "{urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2}CreditNote",
)
#: Largest XML we parse (an e-invoice is a few kB to a few hundred kB).
MAX_XML = 5 * 1024 * 1024
#: Largest decompressed PDF stream we look into.
MAX_STREAM = 5 * 1024 * 1024

_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)


def _text(node: Element | None, path: str) -> str:
    """Text of the first element at a path, stripped.

    Args:
        node: Where to look.
        path: XPath with the ``cac``/``cbc`` prefixes.

    Returns:
        The text, or an empty string.
    """
    if node is None:
        return ""
    found = node.find(path, NS)
    return (found.text or "").strip() if found is not None else ""


def parse_xml(data: bytes) -> Extraction | None:
    """Read a UBL invoice or credit note.

    Args:
        data: The XML bytes.

    Returns:
        What was read, or None if this is not a UBL invoice.
    """
    if len(data) > MAX_XML or b"urn:oasis:names:specification:ubl" not in data:
        return None
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
    except (ElementTree.ParseError, DefusedXmlException, ValueError):
        return None
    if root.tag not in ROOTS:
        return None
    sign = Decimal(-1) if root.tag.endswith("CreditNote") else Decimal(1)
    party = root.find("cac:AccountingSupplierParty/cac:Party", NS)
    name = _text(party, "cac:PartyLegalEntity/cbc:RegistrationName") or _text(
        party, "cac:PartyName/cbc:Name"
    )
    vat = _text(party, "cac:PartyTaxScheme/cbc:CompanyID")
    kvk = ""
    legal = party.find("cac:PartyLegalEntity/cbc:CompanyID", NS) if party is not None else None
    if legal is not None and (legal.get("schemeID") in ("0106", "KVK") or legal.text):
        digits = re.sub(r"\D", "", legal.text or "")
        kvk = digits if len(digits) == 8 else ""
    iban = _text(root, "cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID").replace(" ", "")
    total = to_decimal(_text(root, "cac:LegalMonetaryTotal/cbc:PayableAmount"))
    lines: list[ReadLine] = []
    for sub in root.findall("cac:TaxTotal/cac:TaxSubtotal", NS):
        net = to_decimal(_text(sub, "cbc:TaxableAmount")) or Decimal("0.00")
        tax = to_decimal(_text(sub, "cbc:TaxAmount")) or Decimal("0.00")
        rate = to_decimal(_text(sub, "cac:TaxCategory/cbc:Percent"))
        lines.append(ReadLine("", rate, net * sign, tax * sign))
    first_item = _text(root, "cac:InvoiceLine/cac:Item/cbc:Name") or _text(
        root, "cac:CreditNoteLine/cac:Item/cbc:Name"
    )
    for line in lines:
        line.description = first_item[:300]
    return Extraction(
        method="einvoice",
        document_type="invoice",
        supplier_name=name[:200],
        supplier_vat=vat.replace(" ", "")[:20],
        supplier_kvk=kvk,
        supplier_iban=iban[:34],
        number=_text(root, "cbc:ID")[:60],
        date=to_date(_text(root, "cbc:IssueDate")),
        due_date=to_date(_text(root, "cbc:DueDate"))
        or to_date(_text(root, "cac:PaymentMeans/cbc:PaymentDueDate")),
        currency=(_text(root, "cbc:DocumentCurrencyCode") or "EUR")[:3],
        total=total * sign if total is not None else None,
        lines=lines,
        confidence=dict.fromkeys(("supplier", "date", "number", "total", "lines"), 1.0),
    )


def embedded_xml(pdf: bytes) -> bytes | None:
    """Find a UBL invoice embedded in a PDF.

    Looks through the PDF's streams (plain or Flate-compressed) for one that
    holds a UBL document. Streams that decompress beyond a safe size are
    skipped.

    Args:
        pdf: The PDF bytes.

    Returns:
        The XML bytes, or None.
    """
    for match in _STREAM.finditer(pdf):
        raw = match.group(1)
        candidates = [raw]
        try:
            d = zlib.decompressobj()
            inflated = d.decompress(raw, MAX_STREAM)
            if not d.unconsumed_tail:
                candidates.append(inflated)
        except zlib.error:
            pass
        for blob in candidates:
            if b"urn:oasis:names:specification:ubl" in blob:
                start = blob.find(b"<")
                return blob[start:] if start >= 0 else None
    return None


def read(data: bytes, name: str) -> Extraction | None:
    """Read a file as an e-invoice, if it is one.

    Args:
        data: File bytes.
        name: File name (the extension decides where to look).

    Returns:
        What was read, or None when the file is not an e-invoice.
    """
    lower = name.lower()
    if lower.endswith(".xml"):
        return parse_xml(data)
    if lower.endswith(".pdf"):
        xml = embedded_xml(data)
        return parse_xml(xml) if xml else None
    return None
