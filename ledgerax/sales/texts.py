"""Fixed texts, number and date formats of printed sales documents, in Dutch and English.

Only what Ledgerax prints itself is here. Line descriptions and notes are the
user's own words and are printed as typed.
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from ledgerax.web.templatetags.ui import eur

#: Text key -> (Dutch, English).
_TEXTS: dict[str, tuple[str, str]] = {
    "invoice": ("Factuur", "Invoice"),
    "credit_note": ("Creditfactuur", "Credit note"),
    "draft": ("CONCEPT", "DRAFT"),
    "draft_note": (
        "CONCEPT · geen geldige factuur tot deze definitief is",
        "DRAFT · not a valid invoice until finalised",
    ),
    "bill_to": ("Factuur aan", "Bill to"),
    "invoice_date": ("Factuurdatum", "Invoice date"),
    "due_date": ("Vervaldatum", "Due date"),
    "payment_term": ("Betaaltermijn", "Payment term"),
    "days": ("{n} dagen", "{n} days"),
    "day": ("1 dag", "1 day"),
    "your_reference": ("Uw referentie", "Your reference"),
    "credits_invoice": ("Betreft factuur", "Credits invoice"),
    "description": ("Omschrijving", "Description"),
    "quantity": ("Aantal", "Qty"),
    "price": ("Prijs", "Price"),
    "vat": ("Btw", "VAT"),
    "vat_number": ("Btw-nummer", "VAT number"),
    "amount": ("Bedrag", "Amount"),
    "subtotal": ("Subtotaal excl. btw", "Subtotal excl. VAT"),
    "vat_over": ("Btw {rate}% over {base}", "VAT {rate}% on {base}"),
    "total": ("Totaal", "Total"),
    "scan_to_pay": ("Scan en betaal met uw bankapp", "Scan to pay with your banking app"),
    "qr_label": ("QR-code om {amount} te betalen", "Payment QR code for {amount}"),
    "still_open": ("nog te betalen", "still open"),
    "pay_before": ("Betalen vóór of op", "Pay by"),
    "account_name": ("Ten name van", "In the name of"),
    "payment_description": ("Omschrijving", "Description"),
    "qr_hint": (
        "Niet elke bank kan deze code lezen. Lukt het niet, maak het bedrag dan over met de "
        "gegevens hierboven.",
        "Not every bank can read this code. If yours can't, transfer the amount with the "
        "details above.",
    ),
    "please_pay": (
        "Wij verzoeken u {amount}{due}{account} over te maken, onder vermelding van {number}.",
        "Please pay {amount}{due}{account}, quoting {number}.",
    ),
    "please_pay_due": (" uiterlijk {date}", " by {date}"),
    "please_pay_account": (
        " op {iban} ten name van {name}",
        " to {iban} in the name of {name}",
    ),
    "the_number": ("het factuurnummer", "the invoice number"),
    "credit_note_for": (
        "Creditfactuur voor factuur {number}.",
        "Credit note for invoice {number}.",
    ),
    "hours_worked": (
        "Gewerkte uren van {start} tot en met {end}.",
        "Hours worked {start} to {end}.",
    ),
    "as_agreed_in_quote": (
        "Zoals overeengekomen in offerte {number} van {date}.",
        "As agreed in quote {number} of {date}.",
    ),
    "month_to_month": ("{first} tot en met {last}", "{first} to {last}"),
}

#: Dutch month names; Dutch writes them without a capital.
_MONTHS_NL = (
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
)

#: Standard VAT remarks (:mod:`ledgerax.books.vat`) in Dutch. A remark the user
#: worded themselves on the tax rate isn't listed and is printed as typed.
_NOTES_NL = {
    "VAT reverse-charged (btw verlegd).": "Btw verlegd.",
    "No VAT: supply within a VAT unity (fiscale eenheid btw).": (
        "Geen btw: prestatie binnen een fiscale eenheid voor de btw."
    ),
    "VAT reverse-charged, intra-Community supply (art. 196 VAT Directive).": (
        "Btw verlegd, intracommunautaire prestatie (art. 196 Btw-richtlijn)."
    ),
    "0% VAT: intra-Community supply of goods (art. 138 VAT Directive).": (
        "0% btw: intracommunautaire levering van goederen (art. 138 Btw-richtlijn)."
    ),
    "No Dutch VAT: service taxed outside the EU.": (
        "Geen Nederlandse btw: dienst belast buiten de EU."
    ),
    "VAT exempt under the small business scheme (KOR): "
    "vrijgesteld van btw op grond van artikel 25 Wet OB.": (
        "Vrijgesteld van btw op grond van artikel 25 Wet OB (kleineondernemersregeling)."
    ),
    "VAT exempt.": "Vrijgesteld van btw.",
}

#: Country code -> (Dutch, English) for the EU and other common trading partners.
_COUNTRIES: dict[str, tuple[str, str]] = {
    "AT": ("Oostenrijk", "Austria"),
    "AU": ("Australië", "Australia"),
    "BE": ("België", "Belgium"),
    "BG": ("Bulgarije", "Bulgaria"),
    "CA": ("Canada", "Canada"),
    "CH": ("Zwitserland", "Switzerland"),
    "CY": ("Cyprus", "Cyprus"),
    "CZ": ("Tsjechië", "Czechia"),
    "DE": ("Duitsland", "Germany"),
    "DK": ("Denemarken", "Denmark"),
    "EE": ("Estland", "Estonia"),
    "ES": ("Spanje", "Spain"),
    "FI": ("Finland", "Finland"),
    "FR": ("Frankrijk", "France"),
    "GB": ("Verenigd Koninkrijk", "United Kingdom"),
    "GR": ("Griekenland", "Greece"),
    "HR": ("Kroatië", "Croatia"),
    "HU": ("Hongarije", "Hungary"),
    "IE": ("Ierland", "Ireland"),
    "IN": ("India", "India"),
    "IT": ("Italië", "Italy"),
    "LT": ("Litouwen", "Lithuania"),
    "LU": ("Luxemburg", "Luxembourg"),
    "LV": ("Letland", "Latvia"),
    "MT": ("Malta", "Malta"),
    "NL": ("Nederland", "The Netherlands"),
    "NO": ("Noorwegen", "Norway"),
    "PL": ("Polen", "Poland"),
    "PT": ("Portugal", "Portugal"),
    "RO": ("Roemenië", "Romania"),
    "SE": ("Zweden", "Sweden"),
    "SI": ("Slovenië", "Slovenia"),
    "SK": ("Slowakije", "Slovakia"),
    "US": ("Verenigde Staten", "United States"),
}


def _pick(pair: tuple[str, str], language: str) -> str:
    """Take one side of a (Dutch, English) pair.

    Args:
        pair: The two texts.
        language: ``nl``; anything else gives English.

    Returns:
        The text.
    """
    return pair[0] if language == "nl" else pair[1]


def text(language: str, key: str) -> str:
    """Look up a fixed text.

    Args:
        language: ``nl`` or ``en``.
        key: Key of the text.

    Returns:
        The text, possibly with ``{placeholders}``.
    """
    return _pick(_TEXTS[key], language)


def texts(language: str) -> dict[str, str]:
    """All fixed texts in one language, for templates.

    Args:
        language: ``nl`` or ``en``.

    Returns:
        Key to text.
    """
    return {key: _pick(pair, language) for key, pair in _TEXTS.items()}


def vat_note(note: str, language: str) -> str:
    """Translate a standard VAT remark; leave a remark the user wrote alone.

    Args:
        note: The remark on the tax rate.
        language: ``nl`` or ``en``.

    Returns:
        The remark to print.
    """
    return _NOTES_NL.get(note, note) if language == "nl" else note


def country_name(code: str, language: str) -> str:
    """Name of a country.

    Args:
        code: Two-letter country code.
        language: ``nl`` or ``en``.

    Returns:
        The name, or the code itself when it isn't listed.
    """
    pair = _COUNTRIES.get(code)
    return _pick(pair, language) if pair else code


def format_amount(value: Decimal, language: str) -> str:
    """Format euros for the reader: ``€ 1.250,00`` in Dutch, ``€ 1,250.00`` in English.

    Args:
        value: The amount.
        language: ``nl`` or ``en``.

    Returns:
        The formatted amount.
    """
    dutch = eur(value)
    return dutch if language == "nl" else dutch.translate(str.maketrans(".,", ",."))


def format_number(value: Decimal, language: str) -> str:
    """Format a quantity or percentage without needless zeros: ``7,5`` or ``7.5``.

    Args:
        value: The number, at most two decimals.
        language: ``nl`` or ``en``.

    Returns:
        The formatted number.
    """
    number = f"{Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}"
    number = number.rstrip("0").rstrip(".")
    return number.replace(".", ",") if language == "nl" else number


def format_date(value: dt.date, language: str) -> str:
    """Format a date: ``27-12-2026`` in Dutch, ``27 December 2026`` in English.

    The month is written out in English because 03-04-2026 means another day
    to an American reader.

    Args:
        value: The date.
        language: ``nl`` or ``en``.

    Returns:
        The formatted date.
    """
    return f"{value:%d-%m-%Y}" if language == "nl" else f"{value.day} {value:%B %Y}"


def format_months(first: dt.date, last: dt.date, language: str) -> str:
    """Name a run of calendar months: ``januari 2027`` or ``January to March 2027``.

    Args:
        first: A day in the first month.
        last: A day in the last month.
        language: ``nl`` or ``en``.

    Returns:
        The months in words; only the year for January to December.
    """

    def name(day: dt.date) -> str:
        """Name of the month a day is in."""
        return _MONTHS_NL[day.month - 1] if language == "nl" else f"{day:%B}"

    end = f"{name(last)} {last.year}"
    if (first.year, first.month) == (last.year, last.month):
        return end
    if first.year == last.year and (first.month, last.month) == (1, 12):
        return str(first.year)
    start = name(first) if first.year == last.year else f"{name(first)} {first.year}"
    return text(language, "month_to_month").format(first=start, last=end)
