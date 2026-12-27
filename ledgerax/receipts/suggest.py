"""Suggest the supplier, cost account and VAT rate for a receipt.

Suggestions come from the company's own history: the account last used for
this supplier at this VAT rate (on a bill or an expense). A new supplier gets
the account that usually goes with the VAT rate (meals at 9%), else General
costs. People can change every suggestion before booking.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import Case, IntegerField, Value, When

from ledgerax.books.chart import system_account
from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate
from ledgerax.books.vat import VatCode
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import BillLine, Expense
from ledgerax.tenancy.models import Company

#: Account to suggest per VAT treatment for a supplier without history.
FALLBACK_ACCOUNT = {VatCode.PURCHASE_LOW: "4410"}


def find_supplier(company: Company, name: str, vat: str = "", kvk: str = "") -> Contact | None:
    """Find the supplier a receipt is from.

    Matches on VAT number first, then KvK number, then the exact name.

    Args:
        company: The company.
        name: Supplier name as read.
        vat: VAT number as read.
        kvk: KvK number as read.

    Returns:
        The contact, or None for a new supplier.
    """
    qs = Contact.objects.filter(company=company, is_active=True)
    if vat:
        hit = qs.filter(vat_number__iexact=vat.replace(" ", "")).first()
        if hit:
            return hit
    if kvk:
        hit = qs.filter(kvk_number=kvk).first()
        if hit:
            return hit
    if name:
        return qs.filter(name__iexact=name.strip()).order_by("-is_supplier").first()
    return None


def vat_code_for(rate: Any, net: Decimal, vat: Decimal) -> str:
    """The purchase VAT code for a line, from its rate or its amounts.

    Args:
        rate: VAT percentage as read, or None/empty.
        net: Amount excluding VAT.
        vat: VAT amount.

    Returns:
        ``P21``, ``P9`` or ``P0``.
    """
    pct: Decimal | None
    try:
        pct = Decimal(str(rate)) if rate not in (None, "") else None
    except ArithmeticError:
        pct = None
    if pct is None:
        if not vat or not net:
            return VatCode.PURCHASE_NONE
        pct = vat / net * 100
    if pct >= 15:
        return VatCode.PURCHASE_HIGH
    if pct > 0:
        return VatCode.PURCHASE_LOW
    return VatCode.PURCHASE_NONE


def _same_code_first(code: str) -> Case:
    """Sort key putting rows with this VAT code first.

    Args:
        code: VAT code.

    Returns:
        A ``Case`` expression: 0 for the same code, 1 otherwise.
    """
    return Case(When(vat_code=code, then=Value(0)), default=Value(1), output_field=IntegerField())


def account_for(
    company: Company, contact: Contact | None, merchant: str, code: str
) -> LedgerAccount:
    """The cost account to suggest for a line.

    Args:
        company: The company.
        contact: The supplier, if matched.
        merchant: Shop name as read.
        code: The line's VAT code.

    Returns:
        A cost account.
    """
    if contact is not None:
        line = (
            BillLine.objects.filter(bill__company=company, bill__contact=contact)
            .order_by(_same_code_first(code), "-bill__bill_date", "-id")
            .select_related("expense_account")
            .first()
        )
        if line is not None and line.expense_account.is_active:
            return line.expense_account
    if merchant:
        exp = (
            Expense.objects.filter(company=company, merchant__iexact=merchant.strip())
            .order_by(_same_code_first(code), "-date", "-id")
            .select_related("expense_account")
            .first()
        )
        if exp is not None and exp.expense_account.is_active:
            return exp.expense_account
    fallback = FALLBACK_ACCOUNT.get(code)  # type: ignore[call-overload]
    if fallback:
        acc = LedgerAccount.objects.filter(company=company, code=fallback, is_active=True).first()
        if acc is not None:
            return acc
    return system_account(company, "general_expense")


def fill_lines(
    company: Company, contact: Contact | None, merchant: str, lines: list[dict[str, Any]]
) -> None:
    """Add a suggested account and tax rate to lines that have none.

    Args:
        company: The company.
        contact: The supplier, if matched.
        merchant: Shop name.
        lines: Receipt lines (changed in place).
    """
    from ledgerax.receipts.checks import dec

    for line in lines:
        code = vat_code_for(line.get("vat_rate"), dec(line.get("net")), dec(line.get("vat")))
        if not line.get("tax_rate"):
            line["tax_rate"] = default_tax_rate(company, code).pk
        if not line.get("account"):
            line["account"] = account_for(company, contact, merchant, code).pk
