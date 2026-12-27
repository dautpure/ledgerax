"""Form for products and services."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms

from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate, rates_for
from ledgerax.catalog.models import Item
from ledgerax.purchases.forms import cost_accounts
from ledgerax.vatschemes.rates import standard_sales_rate
from ledgerax.web.forms import StyledFormMixin


class ItemForm(StyledFormMixin, forms.ModelForm):
    """Add or edit a product or service; new items start at the 21% rates."""

    class Meta:
        model = Item
        fields: ClassVar = [
            "name",
            "description",
            "kind",
            "unit",
            "is_sold",
            "sales_price",
            "sales_tax_rate",
            "revenue_account",
            "is_purchased",
            "purchase_price",
            "purchase_tax_rate",
            "expense_account",
            "is_active",
        ]
        labels: ClassVar = {
            "unit": "Price per",
            "is_sold": "I sell this (show on invoices)",
            "sales_price": "Sales price (excl. VAT)",
            "sales_tax_rate": "VAT on invoices",
            "is_purchased": "I buy this (show on bills)",
            "purchase_price": "Cost price (excl. VAT)",
            "purchase_tax_rate": "VAT on bills",
            "expense_account": "Cost account",
        }
        help_texts: ClassVar = {
            "description": "Text put on the line. Leave empty to use the name.",
            "revenue_account": "Leave on automatic to follow the VAT rate.",
            "is_active": "Inactive items are hidden from new lines.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        inst = self.instance
        sales = self.fields["sales_tax_rate"]
        sales.queryset = rates_for(company, "sales", include=[inst.sales_tax_rate_id])  # type: ignore[attr-defined]
        purchase = self.fields["purchase_tax_rate"]
        purchase.queryset = rates_for(company, "purchase", include=[inst.purchase_tax_rate_id])  # type: ignore[attr-defined]
        accounts = LedgerAccount.objects.filter(company=company, is_active=True).order_by("code")
        revenue = self.fields["revenue_account"]
        revenue.queryset = accounts.filter(type=LedgerAccount.Type.REVENUE)  # type: ignore[attr-defined]
        revenue.empty_label = "Automatic (by VAT rate)"  # type: ignore[attr-defined]
        self.fields["expense_account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        for name in ("sales_price", "purchase_price"):
            self.fields[name].widget.attrs.update({"step": "0.01", "class": "input text-right"})
        if not inst.pk and not self.is_bound:
            # Prefilled so a new item needs only a name and a price.
            self.initial.setdefault("sales_tax_rate", standard_sales_rate(company).pk)
            self.initial.setdefault("purchase_tax_rate", default_tax_rate(company, "P21").pk)

    def clean_name(self) -> str:
        """Check the name is unique in the company.

        Returns:
            The stripped name.

        Raises:
            forms.ValidationError: If another item has this name.
        """
        name = self.cleaned_data["name"].strip()
        others = Item.objects.filter(company=self.company, name__iexact=name)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError("Another item already has this name.")
        return name

    def clean(self) -> dict[str, Any]:
        """Drop the defaults of a side that isn't ticked, so they aren't saved.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        if not data.get("is_purchased"):
            data["purchase_tax_rate"] = None
            data["purchase_price"] = None
            data["expense_account"] = None
        return data
