"""UI template helpers: inline SVG icons and Dutch money formatting."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django import template
from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe

register = template.Library()

#: Icon name -> SVG path data (24x24, stroke icons in the Lucide style).
ICONS: dict[str, str] = {
    "home": '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M10 21v-6h4v6"/>',
    "calendar": '<rect x="3" y="4.5" width="18" height="16.5" rx="2"/><path d="M16 2.5v4M8 2.5v4M3 10h18"/>',
    "users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M21.5 20a6.5 6.5 0 0 0-4-6"/>',
    "document": '<path d="M14 3H6.5A1.5 1.5 0 0 0 5 4.5v15A1.5 1.5 0 0 0 6.5 21h11a1.5 1.5 0 0 0 1.5-1.5V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
    "receipt": '<path d="M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2z"/><path d="M9 8h6M9 12h6"/>',
    "inbox": '<path d="M3 13h5l1.5 3h5L16 13h5"/><path d="M5.5 5h13L21 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-6z"/>',
    "card": '<rect x="2.5" y="5" width="19" height="14" rx="2"/><path d="M2.5 10h19M6.5 15h4"/>',
    "bank": '<path d="M3 10h18L12 4z"/><path d="M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3 21h18"/>',
    "percent": '<path d="M19 5 5 19"/><circle cx="6.5" cy="6.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/>',
    "book": '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "wallet": '<path d="M19 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4"/><path d="M21 11h-5a2 2 0 0 0 0 4h5z"/>',
    "shield": '<path d="M12 3 4.5 6v6c0 4.5 3.2 7.8 7.5 9 4.3-1.2 7.5-4.5 7.5-9V6z"/><path d="m9 12 2 2 4-4"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "bell": '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/>',
    "chevrons": '<path d="m7 15 5 5 5-5M7 9l5-5 5 5"/>',
    "car": '<path d="M3 17v-4l2.2-5.2A2 2 0 0 1 7 6.5h10a2 2 0 0 1 1.8 1.3L21 13v4h-2"/><path d="M3 17h2m4 0h6M3 13h18"/><circle cx="7" cy="17" r="2"/><circle cx="17" cy="17" r="2"/>',
    "building": '<rect x="4" y="2.5" width="16" height="19" rx="1.5"/><path d="M9 21.5v-4h6v4M8 7h.01M12 7h.01M16 7h.01M8 11h.01M12 11h.01M16 11h.01M8 15h.01M12 15h.01M16 15h.01"/>',
    "logout": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5M21 12H9"/>',
    "lock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "arrow-right": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "check": '<path d="m5 12 5 5L20 7"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3.5 7 8.5 6 8.5-6"/>',
    "alert": '<path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17h.01"/>',
    "sparkles": '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2 2M16 16l2 2M6 18l2-2M16 8l2-2"/>',
    "tag": '<path d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z"/><path d="M7.5 7.5h.01"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "chevron-right": '<path d="m9 6 6 6-6 6"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 0 1 4.9.7c0 1.7-2.4 2.3-2.4 2.3M12 16.5h.01"/>',
    "academy": '<path d="M2 9l10-5 10 5-10 5z"/><path d="M6 11v5c0 1.7 2.7 3 6 3s6-1.3 6-3v-5M22 9v6"/>',
    "trending": '<path d="m3 17 6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "network": '<rect x="9" y="2.5" width="6" height="5" rx="1"/><rect x="2.5" y="16.5" width="6" height="5" rx="1"/><rect x="15.5" y="16.5" width="6" height="5" rx="1"/><path d="M12 7.5V12M5.5 16.5V12h13v4.5"/>',
    "folder": '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4.6l2 2.5h8.4A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/>',
    "paperclip": '<path d="m21 11.5-8.6 8.6a5.5 5.5 0 0 1-7.8-7.8l8.9-8.9a3.7 3.7 0 0 1 5.2 5.2l-8.9 8.9a1.8 1.8 0 0 1-2.6-2.6l8.2-8.2"/>',
    "upload": '<path d="M12 15V3M7 8l5-5 5 5"/><path d="M3 15v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4"/>',
    "cloud-upload": '<path d="M7 18.5a4.5 4.5 0 0 1-.6-9A6 6 0 0 1 18 8.6a4.5 4.5 0 0 1 .5 9"/><path d="M12 20.5v-8M8.8 15.5 12 12.3l3.2 3.2"/>',
    "download": '<path d="M12 3v12M7 10l5 5 5-5"/><path d="M3 15v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4"/>',
    "chat": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.6A8 8 0 1 1 21 12Z"/><path d="M8.5 11h7M8.5 14.5h4.5"/>',
    "list": '<path d="M9 6h11M9 12h11M9 18h11"/><path d="m3.5 6 1 1 2-2M3.5 12l1 1 2-2M3.5 18l1 1 2-2"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.5v.01"/>',
    "repeat": '<path d="m17 2 3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12"/><path d="m7 22-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/>',
    "x": '<path d="M18 6 6 18M6 6l12 12"/>',
    "star": '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',
    "more": '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    "arrow-up": '<path d="M12 19V5M5 12l7-7 7 7"/>',
    "arrow-down": '<path d="M12 5v14M19 12l-7 7-7-7"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "pencil": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
    "database": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
}


@register.simple_tag
def icon(name: str, css: str = "size-4") -> SafeString:
    """Render an inline SVG icon.

    Args:
        name: Key of :data:`ICONS`.
        css: Extra CSS classes (size, colour).

    Returns:
        Safe SVG markup; an empty string for unknown names.
    """
    paths = ICONS.get(name)
    if not paths:
        return mark_safe("")
    return format_html(
        '<svg class="{}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"'
        ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>',
        css,
        mark_safe(paths),  # noqa: S308 - paths are constants defined above
    )


@register.filter
def eur(value: object) -> str:
    """Format an amount the Dutch way: ``€ 1.250,00`` and ``€ -12,50``.

    Args:
        value: A Decimal, int, float or numeric string.

    Returns:
        The formatted amount, or an empty string for non-numeric input.
    """
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return ""
    sign = "-" if amount < 0 else ""
    whole, frac = f"{abs(amount):.2f}".split(".")
    groups: list[str] = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"€ {sign}{'.'.join(groups)},{frac}"


@register.filter
def eur_signed(value: object) -> str:
    """Format a bank amount with an explicit plus for money in: ``€ +500,00``.

    Args:
        value: A Decimal, int, float or numeric string.

    Returns:
        The formatted amount, or an empty string for non-numeric input.
    """
    text = eur(value)
    return text if not text or "-" in text or text == "€ 0,00" else text.replace("€ ", "€ +", 1)


@register.filter
def iban(value: object) -> str:
    """Group an IBAN in fours, as printed on statements.

    Args:
        value: A compact IBAN.

    Returns:
        E.g. ``NL91 ABNA 0417 1643 00``.
    """
    text = "".join(str(value or "").split())
    return " ".join(text[i : i + 4] for i in range(0, len(text), 4))


#: Bank code in a Dutch IBAN -> short name on the bank's tile.
BANK_SHORT = {
    "INGB": "ING",
    "RABO": "RABO",
    "ABNA": "ABN",
    "BUNQ": "bunq",
    "KNAB": "Knab",
    "TRIO": "TRIO",
    "SNSB": "SNS",
    "ASNB": "ASN",
    "RBRB": "RBS",
    "REVO": "REV",
}


@register.filter
def bank_short(value: object) -> str:
    """Short name of the bank an IBAN belongs to.

    Args:
        value: An IBAN.

    Returns:
        E.g. ``ING``; empty when the bank isn't known.
    """
    return BANK_SHORT.get("".join(str(value or "").split())[4:8].upper(), "")


#: Document status -> badge class (see ``assets/app.css``).
STATUS_BADGES = {
    "draft": "badge-draft",
    "open": "badge-sent",
    "paid": "badge-paid",
    "sent": "badge-sent",
    "accepted": "badge-paid",
    "invoiced": "badge-filed",
    "declined": "badge-overdue",
    "expired": "badge-warning",
    "active": "badge-paid",
    "paused": "badge-warning",
    "ended": "badge-draft",
    "overdue": "badge-overdue",
    "credited": "badge-filed",
    "void": "badge-draft",
    "filed": "badge-filed",
    "locked": "badge-locked",
    "finalised": "badge-locked",
    "unmatched": "badge-warning",
    "partly matched": "badge-sent",
    "partial": "badge-sent",
    "matched": "badge-paid",
}


@register.filter
def status_badge(status: object) -> str:
    """Return the badge class for a document status.

    Args:
        status: A status value or label such as ``"open"`` or ``"Overdue"``.

    Returns:
        A ``badge-*`` class; ``badge-draft`` for unknown values.
    """
    return STATUS_BADGES.get(str(status).lower(), "badge-draft")


@register.filter
def hours(value: object) -> str:
    """Format decimal hours as ``7:30`` (hours and minutes).

    Args:
        value: Hours as a Decimal or number, e.g. ``7.5``.

    Returns:
        ``h:mm``, or an empty string for non-numeric input.
    """
    try:
        minutes = int((Decimal(str(value)) * 60).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return ""
    return f"{minutes // 60}:{minutes % 60:02d}"


@register.filter
def pct(value: object) -> str:
    """Format a percentage the Dutch way without needless decimals: ``100%``, ``60,5%``.

    Args:
        value: A Decimal or number, e.g. ``Decimal("60.50")``.

    Returns:
        The formatted percentage, or an empty string for empty or non-numeric input.
    """
    if value is None or value == "":
        return ""
    try:
        number = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return ""
    text = f"{number:f}".rstrip("0").rstrip(".") if "." in f"{number:f}" else f"{number:f}"
    return f"{text.replace('.', ',')}%"


@register.filter
def km(value: object) -> str:
    """Format kilometres the Dutch way, one decimal only when needed: ``1.234``, ``12,5``.

    Args:
        value: Kilometres as a Decimal or number.

    Returns:
        The number without a unit, or an empty string for empty or non-numeric input.
    """
    if value is None or value == "":
        return ""
    try:
        number = Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return ""
    text = f"{number:,.1f}".removesuffix(".0")
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


#: Words left out of company initials, e.g. "B.V." in "Forcelocker B.V.".
_INITIALS_SKIP = {"b.v.", "bv", "n.v.", "nv", "v.o.f.", "vof", "the", "de", "het"}


@register.filter
def initials(name: object) -> str:
    """Two-letter initials of a company name for its avatar: "Forcelocker Holding B.V." -> "FH".

    Args:
        name: The company name.

    Returns:
        Up to two capital letters; the first two letters for a one-word name.
    """
    words = [w for w in str(name).split() if w.lower() not in _INITIALS_SKIP and w[:1].isalnum()]
    if not words:
        return str(name)[:2].upper()
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


@register.filter
def whole(value: object) -> str:
    """Format a whole-euro amount the Dutch way, as on the VAT return form.

    Args:
        value: A Decimal or int, e.g. ``4785`` or ``-1200``.

    Returns:
        E.g. ``4.785`` or ``-1.200``; empty for None.
    """
    if value is None or value == "":
        return ""
    number = int(Decimal(str(value)))
    return f"{number:,}".replace(",", ".")


#: Short legal form names for badges.
LEGAL_FORM_SHORT = {
    "bv": "BV",
    "holding_bv": "Holding BV",
    "eenmanszaak": "Eenmanszaak",
    "vof": "VOF",
    "stichting": "Stichting",
    "other": "Other",
}


@register.filter
def legal_form_short(value: object) -> str:
    """Short name of a legal form for badges, e.g. ``holding_bv`` → ``Holding BV``.

    Args:
        value: A ``Company.LegalForm`` value.

    Returns:
        The short name, or the value itself when unknown.
    """
    return LEGAL_FORM_SHORT.get(str(value), str(value))


@register.filter
def get(mapping: object, key: object) -> object:
    """Look up a key in a dict from a template: ``{{ counts|get:section.title }}``.

    Args:
        mapping: A dict (anything else gives None).
        key: The key.

    Returns:
        The value, or None.
    """
    return mapping.get(key) if isinstance(mapping, dict) else None
