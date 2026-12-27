"""Demo invoice designs: a logo, a colour and closing texts per demo company."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from ledgerax.sales.models import InvoiceSettings
from ledgerax.tenancy.models import Company

#: Design and colour per demo company, in turn.
DESIGNS = (
    (InvoiceSettings.Template.MODERN, "#3d4df5"),
    (InvoiceSettings.Template.CLASSIC, "#047857"),
    (InvoiceSettings.Template.COMPACT, "#b45309"),
)


def _logo(name: str, color: str) -> bytes:
    """Draw a simple logo: the company's initials in a coloured square.

    Args:
        name: Company name.
        color: Background colour, ``#rrggbb``.

    Returns:
        PNG data.
    """
    initials = "".join(word[0] for word in name.split()[:2]).upper()
    picture = Image.new("RGBA", (240, 240), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    draw.rounded_rectangle((0, 0, 239, 239), radius=52, fill=color)
    draw.text((120, 120), initials, fill="white", font=ImageFont.load_default(120), anchor="mm")
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def seed_invoice_design(company: Company, index: int) -> InvoiceSettings:
    """Give one demo company an invoice design.

    Args:
        company: A demo company that sends invoices.
        index: Position in the account, so neighbours look different.

    Returns:
        The saved design.
    """
    template, accent = DESIGNS[index % len(DESIGNS)]
    return InvoiceSettings.objects.create(
        account_id=company.account_id,
        company=company,
        template=template,
        accent=accent,
        logo=_logo(company.name, accent),
        footer_nl="Bedankt voor de prettige samenwerking.",
        footer_en="Thank you for your business.",
        default_payment_days=14,
    )
