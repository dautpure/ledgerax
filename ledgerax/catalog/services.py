"""Suggested starting items and the data line forms use to prefill from an item."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ledgerax.books.chart import ensure_chart
from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate
from ledgerax.catalog.models import Item
from ledgerax.tenancy.models import Company

K, U = Item.Kind, Item.Unit


@dataclass(frozen=True)
class Suggestion:
    """A typical product or service of a Dutch freelancer or small BV.

    Attributes:
        name: Item name.
        kind: Service or product.
        unit: Price unit.
        sales_code: VAT code of the sales rate, or empty if not sold.
        purchase_code: VAT code of the purchase rate, or empty if not bought.
        expense_code: Ledger account code for bills.
        price: Default sales price, if any.
        description: Text for the line.
    """

    name: str
    kind: str
    unit: str
    sales_code: str = ""
    purchase_code: str = ""
    expense_code: str = ""
    price: Decimal | None = None
    description: str = ""


#: Items added by "Add suggested items". Rates and accounts follow the
#: company's own tax rates and chart, so they stay editable.
SUGGESTED_ITEMS: tuple[Suggestion, ...] = (
    Suggestion("Consulting", K.SERVICE, U.HOUR, "S21", description="Consulting services"),
    Suggestion("Project work (fixed price)", K.SERVICE, U.FIXED, "S21"),
    Suggestion("Training day", K.SERVICE, U.DAY, "S21", description="Training / workshop"),
    Suggestion(
        "Travel costs recharged",
        K.SERVICE,
        U.KM,
        "S21",
        price=Decimal("0.23"),
        description="Travel costs (km)",
    ),
    Suggestion("Books and e-books", K.PRODUCT, U.PIECE, "S9"),
    Suggestion("Software subscription", K.SERVICE, U.MONTH, "", "P21", "4310"),
    Suggestion("Telephone and internet", K.SERVICE, U.MONTH, "", "P21", "4320"),
    Suggestion("Accountant fees", K.SERVICE, U.FIXED, "", "P21", "4510"),
    Suggestion("Business lunch", K.SERVICE, U.PIECE, "", "P9", "4410"),
    Suggestion("Insurance premium", K.SERVICE, U.YEAR, "", "P0", "4520"),
    Suggestion("Subcontractor hours", K.SERVICE, U.HOUR, "", "P21", "7100"),
)


def add_suggested_items(company: Company) -> int:
    """Add the suggested items the company doesn't have yet (matched by name).

    Args:
        company: The company.

    Returns:
        The number of items added.
    """
    ensure_chart(company)
    have = set(Item.objects.filter(company=company).values_list("name", flat=True))
    accounts = {a.code: a for a in LedgerAccount.objects.filter(company=company, is_active=True)}
    added = 0
    for s in SUGGESTED_ITEMS:
        if s.name in have or (s.expense_code and s.expense_code not in accounts):
            continue
        Item(
            company=company,
            name=s.name,
            description=s.description,
            kind=s.kind,
            unit=s.unit,
            is_sold=bool(s.sales_code),
            sales_price=s.price,
            sales_tax_rate=default_tax_rate(company, s.sales_code) if s.sales_code else None,
            is_purchased=bool(s.purchase_code),
            purchase_tax_rate=(
                default_tax_rate(company, s.purchase_code) if s.purchase_code else None
            ),
            expense_account=accounts.get(s.expense_code),
        ).save()
        added += 1
    return added


def _str(value: Any) -> str:
    """Format an optional id or amount for JSON.

    Args:
        value: An id, Decimal or None.

    Returns:
        The value as text, or an empty string.
    """
    return "" if value is None else str(value)


def sales_picker_data(company: Company) -> dict[str, dict[str, str]]:
    """What picking an item fills in on an invoice line.

    Args:
        company: The company.

    Returns:
        ``{item id: {description, price, rate, kind, account}}`` for active sold items.
    """
    return {
        str(i.pk): {
            "description": i.line_text,
            "price": _str(i.sales_price),
            "rate": _str(i.sales_tax_rate_id),
            "kind": i.kind,
            "account": _str(i.revenue_account_id),
        }
        for i in Item.objects.filter(company=company, is_active=True, is_sold=True)
    }


def purchase_picker_data(company: Company) -> dict[str, dict[str, str]]:
    """What picking an item fills in on a bill line.

    Args:
        company: The company.

    Returns:
        ``{item id: {description, price, rate, account}}`` for active bought items.
    """
    return {
        str(i.pk): {
            "description": i.line_text,
            "price": _str(i.purchase_price),
            "rate": _str(i.purchase_tax_rate_id),
            "account": _str(i.expense_account_id),
        }
        for i in Item.objects.filter(company=company, is_active=True, is_purchased=True)
    }
