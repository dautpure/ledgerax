"""Per-company tax rates: the Dutch starting set and lookups used by forms and documents.

Rates are created lazily, the same way as the chart of accounts: the first
screen or document that needs them calls :func:`ensure_tax_rates`.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.db.models import Q, QuerySet

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.vat import DEFAULT_RATE_CODES, RULES, VatCode, rule, side_codes
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company

#: Short names for the starting rates (the VatCode label is the long form).
DEFAULT_NAMES: dict[str, str] = {
    "S21": "21% high rate",
    "S9": "9% low rate",
    "S0": "0% zero rate",
    "SRC": "Reverse charge NL (verlegd)",
    "SEU": "EU business, reverse charge (ICP)",
    "SEG": "EU business, goods 0% (ICP)",
    "SNE": "Service outside the EU (no Dutch VAT)",
    "SKR": "KOR, VAT exempt",
    "SEX": "Export outside the EU",
    "SVR": "Exempt (vrijgesteld)",
    "SFE": "Within VAT unity (no VAT)",
    "P21": "21% input VAT",
    "P9": "9% input VAT",
    "P0": "No VAT",
    "PRC": "Reverse charge received NL (21%)",
    "PEU": "EU supplier, reverse charge (21%)",
    "PIM": "Non-EU service, reverse charge (21%)",
}


def ensure_tax_rates(company: Company) -> int:
    """Give a company the Dutch starting rates it doesn't have yet.

    Safe to call often: it does one query once the rates exist. A starting
    rate the user renamed, changed or switched off is left alone.

    Args:
        company: The company.

    Returns:
        The number of rates created.
    """
    with system_setup():
        return _ensure_tax_rates(company)


def _ensure_tax_rates(company: Company) -> int:
    """Do the work of :func:`ensure_tax_rates`.

    Args:
        company: The company.

    Returns:
        The number of rows created.
    """
    have = set(
        TaxRate.objects.filter(company=company, is_system=True).values_list("treatment", flat=True)
    )
    taken = set(TaxRate.objects.filter(company=company).values_list("name", flat=True))
    created = 0
    for code in DEFAULT_RATE_CODES:
        if code in have:
            continue
        r = RULES[code]
        name = DEFAULT_NAMES.get(code, VatCode(code).label)
        if name in taken:
            name = f"{name} (standard)"
        TaxRate(
            company=company,
            name=name,
            treatment=code,
            rate=r.rate,
            invoice_note=r.invoice_note,
            is_system=True,
        ).save()
        created += 1
    return created


def rates_for(company: Company, side: str, *, include: Iterable[int] = ()) -> QuerySet[TaxRate]:
    """Active rates for sales or purchase documents.

    Args:
        company: The company.
        side: ``"sales"`` or ``"purchase"``.
        include: Ids to keep even if inactive (rates already used on a line
            being edited).

    Returns:
        A queryset in picker order. The KOR rate is offered only to a company
        that uses (or used) the small business scheme.
    """
    from ledgerax.vatschemes.status import knows_kor

    ensure_tax_rates(company)
    codes = side_codes(side)
    if side == "sales" and not knows_kor(company):
        codes.remove(VatCode.SALES_KOR.value)
    qs = TaxRate.objects.filter(company=company, treatment__in=codes)
    ids = [i for i in include if i]
    if ids:
        return qs.filter(Q(is_active=True) | Q(pk__in=ids))
    return qs.filter(is_active=True)


def default_tax_rate(company: Company, code: str) -> TaxRate:
    """The rate to use for a VAT treatment, e.g. a customer's default.

    Prefers the starting rate of that treatment if it is active, then any
    active rate with the same treatment, then the starting rate even if
    switched off (so documents never end up without a rate).

    Args:
        company: The company.
        code: A :class:`~ledgerax.books.vat.VatCode` value.

    Returns:
        The rate.
    """
    ensure_tax_rates(company)
    qs = TaxRate.objects.filter(company=company, treatment=code)
    return (
        qs.filter(is_active=True).order_by("-is_system", "position", "id").first()
        or qs.order_by("-is_system", "id").first()
        or TaxRate.objects.get(company=company, treatment=code, is_system=True)
    )


def line_rate(line: Any) -> Decimal:
    """The VAT percentage of a document line.

    Lines store the percentage they were saved with (``vat_rate``). Older
    lines without one fall back to the rate of their VAT code.

    Args:
        line: An invoice line, bill line or expense.

    Returns:
        The percentage.
    """
    if line.vat_rate is not None:
        return Decimal(line.vat_rate)
    return rule(line.vat_code).rate


def apply_tax_rate(line: Any) -> None:
    """Copy treatment and percentage from a line's tax rate onto the line.

    Called from the line models' ``save``; lines without a tax rate keep
    their VAT code and get its standard percentage.

    Args:
        line: An invoice line, bill line or expense (not saved yet).
    """
    if line.tax_rate_id:
        line.vat_code = line.tax_rate.treatment
        line.vat_rate = line.tax_rate.rate
    elif line.vat_rate is None:
        line.vat_rate = rule(line.vat_code).rate


def refresh_rates(lines: Iterable[Any]) -> None:
    """Bring draft lines up to date with their tax rate's current percentage.

    A draft saved before the user changed a rate picks up the new rate when
    it is saved again or finalised. Finalised documents are never refreshed.

    Args:
        lines: Lines of a draft document.
    """
    for line in lines:
        if line.tax_rate_id and (
            line.vat_rate != line.tax_rate.rate or line.vat_code != line.tax_rate.treatment
        ):
            line.save()


def contact_rate_map(
    company: Company, contacts: Iterable[Any], side: str
) -> dict[str, dict[str, Any]]:
    """Default tax rate per contact, for prefilling new document lines in the browser.

    A contact whose treatment is not the standard 21% (an EU business,
    export, a foreign supplier) *overrides* the rate of a picked item: an
    item sold at 21% to a German business is still reverse-charged.
    ``goods`` and ``digital`` are given when an item of that kind needs yet
    another rate for this customer (0% goods to an EU business, or the
    consumer's own rate under the one-stop shop).

    Args:
        company: The company.
        contacts: Customers or suppliers.
        side: ``"sales"`` or ``"purchase"``.

    Returns:
        ``{contact id: {"rate": tax rate id, "override": bool}}``, plus
        ``"goods"`` and ``"digital"`` rate ids where they differ.
    """
    if side == "sales":
        from ledgerax.vatschemes.rates import sales_rate_map

        return sales_rate_map(company, contacts)
    cache: dict[str, int] = {}
    out: dict[str, dict[str, Any]] = {}
    for c in contacts:
        code = c.purchase_vat_code
        if code not in cache:
            cache[code] = default_tax_rate(company, code).pk
        out[str(c.pk)] = {"rate": cache[code], "override": code != "P21"}
    return out


def account_rate_map(company: Company) -> dict[str, int]:
    """Tax rate suggested by each cost account (its default VAT code).

    Picking "Meals and representation" on a bill line, for example, moves
    the line to 9% input VAT.

    Args:
        company: The company.

    Returns:
        ``{ledger account id: tax rate id}`` for accounts with a default.
    """
    cache: dict[str, int] = {}
    out: dict[str, int] = {}
    for pk, code in (
        LedgerAccount.objects.filter(company=company)
        .exclude(default_vat_code="")
        .values_list("pk", "default_vat_code")
    ):
        if RULES[code].side != "purchase":
            continue
        if code not in cache:
            cache[code] = default_tax_rate(company, code).pk
        out[str(pk)] = cache[code]
    return out


class TaxedLineMixin:
    """Display helpers for models with ``tax_rate``, ``vat_rate`` and ``vat_code``."""

    @property
    def vat_percent(self) -> Decimal:
        """The VAT percentage of this line."""
        return line_rate(self)

    @property
    def vat_label(self) -> str:
        """Name of the tax rate, or the VAT code's label for older lines."""
        tax = getattr(self, "tax_rate", None)
        return tax.name if tax else VatCode(self.vat_code).label  # type: ignore[attr-defined]
