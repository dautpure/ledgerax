"""Checks before an invoice is finalised: does its VAT fit the KOR, ICP and OSS rules?"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ledgerax.books.posting import PostingError
from ledgerax.books.vat import EU_COUNTRIES, ICP_CODES, OSS_CODES, VatCode
from ledgerax.core.money import ZERO
from ledgerax.vatschemes.status import VS, oss_active, scheme_of, status_from
from ledgerax.vatschemes.vat_ids import vat_id_problem

if TYPE_CHECKING:
    from ledgerax.sales.models import Invoice, InvoiceLine

#: Dutch treatments that make way for the exemption under the KOR.
REPLACED_BY_KOR = frozenset({"S21", "S9", "SOT", "S0", "SRC", "SEG", "SEX"})


def check_schemes(invoice: Invoice, lines: list[InvoiceLine]) -> None:
    """Refuse an invoice whose VAT treatment can't be right.

    A credit note for an invoice is never refused: it repeats the treatment
    of the invoice it corrects, even if the company changed scheme since.

    Args:
        invoice: The draft.
        lines: Its lines, with their tax rates.

    Raises:
        PostingError: With what to change, if a line doesn't fit.
    """
    if invoice.is_credit_note and invoice.credited_invoice_id:
        return
    codes = {ln.vat_code for ln in lines}
    contact = invoice.contact
    if codes & ICP_CODES:
        if contact.country not in EU_COUNTRIES:
            raise PostingError(
                f"The ICP rates are for businesses in other EU countries, and {contact} is in "
                f"{contact.country}. Pick another VAT rate."
            )
        problem = vat_id_problem(contact.country, contact.vat_number)
        if problem:
            raise PostingError(
                f"{problem} The invoice and the ICP listing need the VAT number of {contact}."
            )
    scheme = scheme_of(invoice.company)
    if codes & OSS_CODES:
        _check_oss(invoice, lines, active=oss_active(scheme, invoice.issue_date))
    if status_from(invoice.company, scheme, invoice.issue_date) == VS.KOR:
        _check_kor(invoice, lines, codes)
    elif VatCode.SALES_KOR.value in codes:
        raise PostingError(
            f"The KOR exemption doesn't apply on {invoice.issue_date:%d-%m-%Y}. "
            "Pick the normal VAT rate."
        )


def _check_oss(invoice: Invoice, lines: list[InvoiceLine], *, active: bool) -> None:
    """Check the one-stop-shop lines of an invoice.

    Args:
        invoice: The draft.
        lines: Its lines.
        active: Whether the company is in the OSS on the invoice date.

    Raises:
        PostingError: If the company isn't in the OSS, the customer is a
            business, or a rate belongs to another country.
    """
    contact = invoice.contact
    if not active:
        raise PostingError(
            f"You are not in the one-stop shop (OSS) on {invoice.issue_date:%d-%m-%Y}. "
            "Set the start date under VAT returns → OSS, or charge Dutch VAT."
        )
    if contact.vat_number:
        raise PostingError(
            f"{contact} has a VAT number: the one-stop shop is for consumers. "
            "Use the EU business rate."
        )
    for ln in lines:
        if ln.vat_code not in OSS_CODES:
            continue
        country = ln.tax_rate.country if ln.tax_rate else ""
        if country != contact.country:
            raise PostingError(
                f"“{ln.description}” has the VAT rate of {country or 'no country'}, but "
                f"{contact} is in {contact.country}."
            )


def _check_kor(invoice: Invoice, lines: list[InvoiceLine], codes: set[str]) -> None:
    """Check an invoice dated under the KOR.

    Args:
        invoice: The draft.
        lines: Its lines.
        codes: Their VAT treatments.

    Raises:
        PostingError: If it charges Dutch VAT, or takes the turnover of the
            year over the limit.
    """
    from ledgerax.vatschemes.kor import kor_limit, kor_turnover

    if codes & REPLACED_BY_KOR:
        raise PostingError(
            "Under the small business scheme (KOR) you charge no VAT. "
            "Set the lines to “KOR, VAT exempt”."
        )
    amount = sum((ln.net_amount for ln in lines if ln.vat_code == VatCode.SALES_KOR.value), ZERO)
    if invoice.is_credit_note or not amount:
        return
    year = invoice.issue_date.year
    if kor_turnover(invoice.company, year) + amount > kor_limit(year):
        raise PostingError(
            f"This invoice takes your {year} turnover over the KOR limit of € {kor_limit(year)}. "
            "The KOR ends with this sale: leave it under VAT → KOR, with the day before this "
            "invoice as the last day, and charge normal VAT on the whole invoice."
        )


def invoice_warnings(invoice: Invoice) -> list[str]:
    """Things to know right after finalising an invoice.

    Args:
        invoice: The finalised invoice.

    Returns:
        Sentences for the user; usually none.
    """
    from ledgerax.vatschemes.oss import OSS_THRESHOLD, consumer_sales

    contact = invoice.contact
    if invoice.is_credit_note or contact.country not in EU_COUNTRIES or contact.vat_number:
        return []
    if oss_active(scheme_of(invoice.company), invoice.issue_date):
        return []
    sales = consumer_sales(invoice.company, invoice.issue_date.year)
    if sales.total <= OSS_THRESHOLD:
        return []
    return [
        f"Your sales of goods and digital services to EU consumers in {invoice.issue_date.year} "
        "are over € 10.000: from the sale that passed it you owe the VAT of the consumer's "
        "country. See VAT → OSS."
    ]
