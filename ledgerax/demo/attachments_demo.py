"""Demo attachments: a small PDF on bills, expenses, contacts and the company.

Each company also gets a few folders (Legal, Contracts → Customers,
Purchases) with files filed in them and tags.

The PDFs are generated (one page of text), so they are tiny and obviously
fake. They hang off demo accounts like every other demo row, so
``purge_demo`` removes them; the stored files stay behind (in AWS the bucket
keeps them for the retention period anyway).
"""

from __future__ import annotations

from django.core.files.uploadedfile import SimpleUploadedFile

from ledgerax.attachments import folders, services
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import Bill, Expense
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

#: At most this many bills and expenses per company get a demo PDF.
PER_KIND = 4


def simple_pdf(lines: list[str]) -> bytes:
    """Build a valid one-page PDF that shows some lines of text.

    Args:
        lines: Text lines, top to bottom (plain ASCII; other characters are dropped).

    Returns:
        The PDF bytes.
    """

    def esc(text: str) -> str:
        """Escape text for a PDF string literal."""
        ascii_text = text.encode("ascii", "ignore").decode()
        return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 12 Tf", "72 770 Td", "16 TL"]
    for i, line in enumerate(lines):
        ops.append(f"({esc(line)}) Tj" if i == 0 else f"T* ({esc(line)}) Tj")
    ops.append("ET")
    stream = "\n".join(ops).encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def _pdf(name: str, lines: list[str]) -> SimpleUploadedFile:
    """Wrap a generated PDF as an upload.

    Args:
        name: File name.
        lines: Text on the page.

    Returns:
        The upload.
    """
    return SimpleUploadedFile(name, simple_pdf(["DEMO DOCUMENT", "", *lines]), "application/pdf")


def seed_company_attachments(company: Company, owner: User) -> int:
    """Attach demo PDFs to a company's records.

    Args:
        company: A demo company (its books already seeded).
        owner: The demo user who uploads them.

    Returns:
        Number of attachments created.
    """
    count = 0
    legal = folders.create_folder(company, "Legal", tags="company", user=owner)
    contracts = folders.create_folder(company, "Contracts", tags="contract", user=owner)
    customers = folders.create_folder(company, "Customers", contracts, user=owner)
    purchases = folders.create_folder(company, "Purchases", user=owner)
    services.add(
        company,
        [_pdf("kvk-extract.pdf", [f"Uittreksel Handelsregister: {company.name}", "KvK demo"])],
        owner,
        note="KvK extract",
        folder=legal,
        tags="kvk",
    )
    count += 1
    for bill in Bill.objects.filter(company=company).select_related("contact")[:PER_KIND]:
        services.add(
            bill,
            [
                _pdf(
                    f"invoice-{bill.supplier_reference}.pdf",
                    [f"Invoice {bill.supplier_reference}", f"From: {bill.contact.name}"],
                )
            ],
            owner,
            folder=purchases,
            tags=[bill.contact.name.split()[0]],
        )
        count += 1
    for exp in Expense.objects.filter(company=company)[:PER_KIND]:
        services.add(
            exp,
            [_pdf(f"receipt-{exp.pk}.pdf", [f"Receipt {exp.merchant}", str(exp.date)])],
            owner,
            tags="receipt",
        )
        count += 1
    contact = Contact.objects.filter(company=company, is_customer=True).first()
    if contact is not None:
        services.add(
            contact,
            [_pdf("framework-agreement.pdf", [f"Framework agreement with {contact.name}"])],
            owner,
            note="Signed",
            folder=customers,
            tags="contract",
        )
        count += 1
    return count
