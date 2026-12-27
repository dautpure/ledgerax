"""A made-up supplier mail, to try e-mailing receipts without a mail server.

Used by the test button on development and staging and by the demo data. The
mail carries a UBL e-invoice and a small logo, so it shows both what becomes a
receipt and what is skipped.
"""

from __future__ import annotations

import datetime as dt
import io
import secrets
from decimal import Decimal
from email.message import EmailMessage
from email.utils import make_msgid


def logo_png() -> bytes:
    """Draw a small logo, as in a mail signature.

    Returns:
        PNG bytes.
    """
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (120, 40), "#0f766e").save(out, "PNG")
    return out.getvalue()


def sample_mail(sender: str, to: str, number: str = "", day: dt.date | None = None) -> bytes:
    """Build a supplier mail with an e-invoice attached.

    Args:
        sender: Who it is from.
        to: The company's receipt address.
        number: Invoice number; random when empty, so every test is new.
        day: Invoice date; today when empty.

    Returns:
        The raw mail.
    """
    from ledgerax.demo.receipts_demo import ubl_invoice

    number = number or f"KP-{secrets.randbelow(900000) + 100000}"
    invoice = ubl_invoice(
        "Kantoorplus B.V.",
        "NL812345678B01",
        "27123456",
        number,
        day or dt.date.today(),
        Decimal("64.50"),
        Decimal(21),
    )
    mail = EmailMessage()
    mail["From"] = sender
    mail["To"] = to
    mail["Subject"] = f"Uw factuur {number}"
    mail["Message-ID"] = make_msgid(domain="ledgerax.test")
    mail.set_content("Beste klant,\n\nIn de bijlage vindt u onze factuur.\n")
    mail.add_attachment(
        invoice, maintype="application", subtype="xml", filename=f"factuur-{number}.xml"
    )
    mail.add_attachment(logo_png(), maintype="image", subtype="png", filename="logo.png")
    return mail.as_bytes()
