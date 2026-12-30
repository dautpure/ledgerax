"""The suggested message with an invoice, credit note or quote, in Dutch and English.

The user can change every word before sending. Reminders have their own texts
in :mod:`ledgerax.sales.reminders`.
"""

from __future__ import annotations

from ledgerax.bank.services import invoice_open_amount
from ledgerax.quotes.models import Quote
from ledgerax.sales.models import Invoice
from ledgerax.sales.payment_qr import awaits_payment, is_valid_iban, payment_qr
from ledgerax.sales.texts import format_amount, format_date
from ledgerax.web.templatetags.ui import iban as format_iban

_GREETING = ("Beste {name},", "Dear {name},")
_SIGN_OFF = ("Met vriendelijke groet,", "Kind regards,")

_INVOICE_SUBJECT = ("Factuur {number} van {company}", "Invoice {number} from {company}")
_INVOICE = (
    "In de bijlage vindt u factuur {number} van {date} voor een bedrag van {total}.",
    "Please find attached invoice {number} of {date} for {total}.",
)
_PAY = (
    "Wilt u {amount}{due}{account} overmaken, onder vermelding van {number}?",
    "Please pay {amount}{due}{account}, quoting {number}.",
)
_DUE = (" uiterlijk {date}", " by {date}")
_ACCOUNT = (" op {iban} ten name van {company}", " to {iban} in the name of {company}")
_QR = (
    "Of scan de QR-code op de factuur met uw bankapp.",
    "Or scan the QR code on the invoice with your banking app.",
)
_PAID = ("Deze factuur is al betaald.", "This invoice has already been paid.")
_QUESTIONS = (
    "Heeft u vragen over de factuur? Beantwoord dan deze e-mail.",
    "Any questions about the invoice? Just reply to this e-mail.",
)

_CREDIT_SUBJECT = (
    "Creditfactuur {number} van {company}",
    "Credit note {number} from {company}",
)
_CREDIT = (
    "In de bijlage vindt u creditfactuur {number} van {date} voor een bedrag van {total}{of}.",
    "Please find attached credit note {number} of {date} for {total}{of}.",
)
_CREDIT_OF = (", bij factuur {number}", ", for invoice {number}")
_CREDIT_QUESTIONS = (
    "Heeft u vragen? Beantwoord dan deze e-mail.",
    "Any questions? Just reply to this e-mail.",
)

_QUOTE_SUBJECT = ("Offerte {number}: {title}", "Quote {number}: {title}")
_QUOTE = (
    "Hierbij ontvangt u onze offerte {number} voor {title}. U kunt de offerte tot en met {date} "
    "online lezen en accepteren:",
    "Here is our quote {number} for {title}. You can read and accept it online until {date}:",
)
_QUOTE_QUESTIONS = (
    "Heeft u vragen of wilt u iets aanpassen? Beantwoord dan deze e-mail.",
    "Any questions, or would you like to change something? Just reply to this e-mail.",
)


def _side(language: str) -> int:
    """Position of a language in the text pairs.

    Args:
        language: ``nl``; anything else gives English.

    Returns:
        0 or 1.
    """
    return 0 if language == "nl" else 1


def _letter(side: int, name: str, company: str, *paragraphs: str) -> str:
    """Put a greeting and a closing around the paragraphs.

    Args:
        side: Position of the language.
        name: The customer.
        company: The sender.
        *paragraphs: The text; empty ones are left out.

    Returns:
        The message.
    """
    parts = [_GREETING[side].format(name=name), *(p for p in paragraphs if p)]
    return "\n\n".join([*parts, f"{_SIGN_OFF[side]}\n{company}"])


def invoice_message(invoice: Invoice, language: str) -> tuple[str, str]:
    """Subject and text for an invoice or credit note.

    Args:
        invoice: A final document.
        language: ``nl`` or ``en``.

    Returns:
        Subject and text.
    """
    side = _side(language)
    company = invoice.company
    values = {
        "number": invoice.number,
        "company": company.name,
        "date": format_date(invoice.issue_date, language),
        "total": format_amount(invoice.total, language),
    }
    name = invoice.contact.name
    if invoice.is_credit_note:
        of = ""
        if invoice.credited_invoice:
            of = _CREDIT_OF[side].format(number=invoice.credited_invoice.number)
        body = _letter(
            side,
            name,
            company.name,
            _CREDIT[side].format(**values, of=of),
            _CREDIT_QUESTIONS[side],
        )
        return _CREDIT_SUBJECT[side].format(**values), body
    pay = ""
    open_amount = invoice_open_amount(invoice)
    if awaits_payment(invoice) and open_amount > 0:
        due = account = ""
        if invoice.due_date:
            due = _DUE[side].format(date=format_date(invoice.due_date, language))
        if is_valid_iban(company.iban):
            account = _ACCOUNT[side].format(iban=format_iban(company.iban), company=company.name)
        pay = _PAY[side].format(
            amount=format_amount(open_amount, language),
            due=due,
            account=account,
            number=invoice.number,
        )
        if payment_qr(invoice) is not None:
            pay = f"{pay} {_QR[side]}"
    elif invoice.status == Invoice.Status.PAID:
        pay = _PAID[side]
    body = _letter(side, name, company.name, _INVOICE[side].format(**values), pay, _QUESTIONS[side])
    return _INVOICE_SUBJECT[side].format(**values), body


def quote_message(quote: Quote, link: str, language: str) -> tuple[str, str]:
    """Subject and text for a quote.

    Args:
        quote: A sent quote.
        link: The customer's web link.
        language: ``nl`` or ``en``.

    Returns:
        Subject and text.
    """
    side = _side(language)
    values = {
        "number": quote.number,
        "title": quote.title,
        "date": format_date(quote.valid_until, language),
    }
    body = _letter(
        side,
        quote.contact.name,
        quote.company.name,
        _QUOTE[side].format(**values),
        link,
        _QUOTE_QUESTIONS[side],
    )
    return _QUOTE_SUBJECT[side].format(**values), body
