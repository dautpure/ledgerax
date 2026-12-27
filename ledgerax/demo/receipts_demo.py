"""Demo data for the receipt inbox of the demo eenmanszaak.

The inbox gets a supermarket receipt with 21% and 9% items waiting for
review (read by AI, with one field it was unsure about), an e-invoice that came
in by e-mail from an unknown sender, an e-invoice that was
read exactly and booked as a bill, a train ticket booked as an expense, and a
private purchase that was rejected. The receipt images are drawn here, so the
demo needs no binary files.
"""

from __future__ import annotations

import datetime as dt
import io
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile

from ledgerax.attachments import services as attachments
from ledgerax.books.models import LedgerAccount
from ledgerax.receipts import inbound, services
from ledgerax.receipts.extraction import Extraction, ReadLine
from ledgerax.receipts.models import Receipt
from ledgerax.receipts.sample_mail import sample_mail
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal


def receipt_png(lines: list[str]) -> bytes:
    """Draw a simple till receipt as a PNG.

    Args:
        lines: Text lines, top to bottom.

    Returns:
        PNG bytes.
    """
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=22)
    img = Image.new("RGB", (520, 60 + 34 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    for i, text in enumerate(lines):
        draw.text((30, 30 + 34 * i), text, fill="black", font=font)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def ubl_invoice(
    supplier: str, vat: str, kvk: str, number: str, day: dt.date, net: D, rate: D
) -> bytes:
    """A minimal UBL 2.1 e-invoice with one VAT rate.

    Args:
        supplier: Supplier name.
        vat: Supplier VAT number.
        kvk: Supplier KvK number.
        number: Invoice number.
        day: Invoice date.
        net: Amount excluding VAT.
        rate: VAT percentage.

    Returns:
        The XML bytes.
    """
    tax = (net * rate / 100).quantize(D("0.01"))
    total = net + tax
    due = day + dt.timedelta(days=14)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
 <cbc:ID>{number}</cbc:ID>
 <cbc:IssueDate>{day:%Y-%m-%d}</cbc:IssueDate>
 <cbc:DueDate>{due:%Y-%m-%d}</cbc:DueDate>
 <cbc:DocumentCurrencyCode>EUR</cbc:DocumentCurrencyCode>
 <cac:AccountingSupplierParty><cac:Party>
  <cac:PartyName><cbc:Name>{supplier}</cbc:Name></cac:PartyName>
  <cac:PartyTaxScheme><cbc:CompanyID>{vat}</cbc:CompanyID></cac:PartyTaxScheme>
  <cac:PartyLegalEntity><cbc:RegistrationName>{supplier}</cbc:RegistrationName>
   <cbc:CompanyID schemeID="0106">{kvk}</cbc:CompanyID></cac:PartyLegalEntity>
 </cac:Party></cac:AccountingSupplierParty>
 <cac:PaymentMeans><cbc:PaymentMeansCode>30</cbc:PaymentMeansCode>
  <cac:PayeeFinancialAccount><cbc:ID>NL91ABNA0417164300</cbc:ID></cac:PayeeFinancialAccount>
 </cac:PaymentMeans>
 <cac:TaxTotal><cbc:TaxAmount currencyID="EUR">{tax}</cbc:TaxAmount>
  <cac:TaxSubtotal><cbc:TaxableAmount currencyID="EUR">{net}</cbc:TaxableAmount>
   <cbc:TaxAmount currencyID="EUR">{tax}</cbc:TaxAmount>
   <cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>{rate}</cbc:Percent></cac:TaxCategory>
  </cac:TaxSubtotal></cac:TaxTotal>
 <cac:LegalMonetaryTotal><cbc:PayableAmount currencyID="EUR">{total}</cbc:PayableAmount>
 </cac:LegalMonetaryTotal>
 <cac:InvoiceLine><cbc:ID>1</cbc:ID><cac:Item><cbc:Name>Web hosting and domain</cbc:Name></cac:Item>
 </cac:InvoiceLine>
</Invoice>""".encode()


def _receipt(company: Company, user: User, name: str, data: bytes, source: str) -> Receipt:
    """Put one file in the inbox without reading it yet.

    Args:
        company: The company.
        user: Who added it.
        name: File name.
        data: File bytes.
        source: Camera or upload.

    Returns:
        The receipt.
    """
    import hashlib

    receipt = Receipt.objects.create(
        company=company,
        account_id=company.account_id,
        source=source,
        file_name=name,
        sha256=hashlib.sha256(data).hexdigest(),
        uploaded_by=user,
        status=Receipt.Status.TO_REVIEW,
    )
    attachments.add(receipt, [SimpleUploadedFile(name, data)], user)
    return receipt


def _as_read(receipt: Receipt, found: Extraction) -> Receipt:
    """Store what the AI "read" (demo receipts are not sent to the AI).

    Args:
        receipt: The receipt.
        found: The details.

    Returns:
        The receipt, saved.
    """
    from django.utils import timezone

    services.apply_extraction(receipt, found)
    receipt.counts_as_scan = False
    receipt.read_at = timezone.now()
    receipt.save()
    return receipt


def seed_company_receipts(company: Company, owner: User) -> int:
    """Fill the receipt inbox of one company.

    Args:
        company: The (eenmanszaak) company.
        owner: Who adds and books the receipts.

    Returns:
        Number of receipts made.
    """
    today = dt.date.today()
    shop_day = today - dt.timedelta(days=2)
    ah = _receipt(
        company,
        owner,
        "IMG_2041.png",
        receipt_png(
            [
                "Albert Heijn 1427",
                f"{shop_day:%d-%m-%Y} 12:41   Bon 0193",
                "Koffiebonen 1kg         21%   19,99",
                "Printpapier A4          21%   16,42",
                "Lunch broodjes            9%   11,99",
                "TOTAAL                         48,40",
                "BTW 21%  over 30,09  =  6,32",
                "BTW  9%  over 11,00  =  0,99",
                "Pinnen  **** 4821",
            ]
        ),
        Receipt.Source.CAMERA,
    )
    _as_read(
        ah,
        Extraction(
            method="ai",
            supplier_name="Albert Heijn",
            number="0193",
            date=shop_day,
            total=D("48.40"),
            card_last4="4821",
            lines=[
                ReadLine("Coffee beans and printer paper", D(21), D("30.09"), D("6.32")),
                ReadLine("Lunch for client meeting", D(9), D("11.00"), D("0.99")),
            ],
            confidence={
                "supplier": 0.98,
                "date": 0.96,
                "number": 0.62,
                "total": 0.99,
                "lines": 0.9,
            },
        ),
    )
    office = LedgerAccount.objects.filter(company=company, code="4300").first()
    if office is not None:
        ah.lines[0]["account"] = office.pk  # coffee and paper are office costs
        ah.save(update_fields=["lines"])
    hosting = _receipt(
        company,
        owner,
        "factuur-HN-2026-8812.xml",
        ubl_invoice(
            "Hostnet B.V.",
            "NL805936514B01",
            "34102633",
            "HN-2026-8812",
            today - dt.timedelta(days=9),
            D("25.00"),
            D(21),
        ),
        Receipt.Source.UPLOAD,
    )
    services.read_receipt(hosting)
    services.book(hosting, owner, kind=Receipt.BookedAs.BILL)
    train_day = today - dt.timedelta(days=6)
    ns = _receipt(
        company,
        owner,
        "ns-ticket.png",
        receipt_png(
            [
                "NS Reizigers",
                f"{train_day:%d-%m-%Y}  Utrecht C - Amsterdam C",
                "Enkele reis 2e klas      9%   9,40",
                "TOTAAL                          9,40",
                "BTW 9%  over 8,62  =  0,78",
            ]
        ),
        Receipt.Source.CAMERA,
    )
    _as_read(
        ns,
        Extraction(
            method="ai",
            supplier_name="NS Reizigers",
            date=train_day,
            total=D("9.40"),
            lines=[ReadLine("Train Utrecht - Amsterdam", D(9), D("8.62"), D("0.78"))],
            confidence=dict.fromkeys(("supplier", "date", "number", "total", "lines"), 0.97),
        ),
    )
    travel = LedgerAccount.objects.filter(company=company, code="4200").first()
    if travel is not None:
        ns.lines[0]["account"] = travel.pk
        ns.save(update_fields=["lines"])
    services.book(ns, owner, kind=Receipt.BookedAs.EXPENSE)
    private = _receipt(
        company,
        owner,
        "IMG_2044.png",
        receipt_png(["Bol.com", f"{today:%d-%m-%Y}", "Kinderboek          9%   14,99"]),
        Receipt.Source.CAMERA,
    )
    _as_read(
        private,
        Extraction(
            method="ai",
            supplier_name="Bol.com",
            date=today,
            total=D("14.99"),
            lines=[ReadLine("Children's book", D(9), D("13.75"), D("1.24"))],
            confidence=dict.fromkeys(("supplier", "date", "number", "total", "lines"), 0.95),
        ),
    )
    services.reject(private, owner, "Private purchase")
    if inbound.enabled():
        to = inbound.full_address(inbound.address_for(company))
        sender = "Kantoorplus <facturen@kantoorplus.test>"
        mail = sample_mail(sender, to, "KP-104417", today - dt.timedelta(days=1))
        inbound.read_now(inbound.ingest(mail, [to], is_test=True))
        return 5
    return 4
