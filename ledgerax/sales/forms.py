"""Forms for invoices, credit notes and their lines."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory

from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import rates_for
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.vatschemes.rates import standard_sales_rate
from ledgerax.web.forms import DateInput, StyledFormMixin


class InvoiceForm(StyledFormMixin, forms.ModelForm):
    """Header of a draft invoice or credit note."""

    class Meta:
        model = Invoice
        fields: ClassVar = ["contact", "issue_date", "due_date", "reference", "notes"]
        widgets: ClassVar = {"issue_date": DateInput(), "due_date": DateInput()}
        labels: ClassVar = {"contact": "Customer", "issue_date": "Invoice date"}
        help_texts: ClassVar = {
            "due_date": "Leave empty to use the customer's payment terms.",
            "notes": "Printed under the lines.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            company=company, is_customer=True, is_active=True
        )


class InvoiceLineForm(StyledFormMixin, forms.ModelForm):
    """One line of a draft invoice.

    Picking an item fills in the description, price, tax rate and revenue
    account (in the browser, and here for any value left empty). New lines
    start at the 21% rate (or the KOR exemption); every value stays editable.
    """

    class Meta:
        model = InvoiceLine
        fields: ClassVar = [
            "item",
            "description",
            "quantity",
            "unit_price",
            "tax_rate",
            "revenue_account",
        ]
        labels: ClassVar = {
            "item": "Item",
            "unit_price": "Price",
            "tax_rate": "VAT",
            "revenue_account": "Revenue account",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        inst = self.instance
        item = self.fields["item"]
        item.queryset = Item.objects.filter(  # type: ignore[attr-defined]
            Q(company=company, is_active=True, is_sold=True) | Q(pk=inst.item_id or 0)
        )
        item.empty_label = "—"  # type: ignore[attr-defined]
        item.required = False
        rate = self.fields["tax_rate"]
        rate.queryset = rates_for(company, "sales", include=[inst.tax_rate_id])  # type: ignore[attr-defined]
        rate.required = True
        rate.empty_label = None  # type: ignore[attr-defined]
        if not inst.pk and "tax_rate" not in self.initial:
            self.initial["tax_rate"] = standard_sales_rate(company).pk
        account = self.fields["revenue_account"]
        account.queryset = LedgerAccount.objects.filter(  # type: ignore[attr-defined]
            company=company, type=LedgerAccount.Type.REVENUE, is_active=True
        )
        account.empty_label = "Automatic (by VAT rate)"  # type: ignore[attr-defined]
        self.fields["description"].required = False
        self.fields["unit_price"].required = False
        self.fields["quantity"].widget.attrs.update({"step": "0.01", "class": "input text-right"})
        self.fields["unit_price"].widget.attrs.update({"step": "0.01", "class": "input text-right"})

    def clean(self) -> dict[str, Any]:
        """Fill empty values from the picked item, then require description and price.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        item: Item | None = data.get("item")
        if item is not None:
            if not data.get("description"):
                data["description"] = item.line_text
            if data.get("unit_price") is None and item.sales_price is not None:
                data["unit_price"] = item.sales_price
            if not data.get("revenue_account") and item.revenue_account_id:
                data["revenue_account"] = item.revenue_account
        if not data.get("description"):
            self.add_error("description", "Enter a description or pick an item.")
        if data.get("unit_price") is None:
            self.add_error("unit_price", "Enter a price.")
        return data


InvoiceLineFormSet = inlineformset_factory(
    Invoice, InvoiceLine, form=InvoiceLineForm, extra=1, can_delete=True, min_num=0
)


class PaymentForm(forms.Form):
    """Date a payment was received or refunded."""

    date = forms.DateField(widget=DateInput(attrs={"class": "input h-8 w-40"}))
