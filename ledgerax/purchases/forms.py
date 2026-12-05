"""Forms for bills and expenses."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory

from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import default_tax_rate, rates_for
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.web.forms import DateInput, StyledFormMixin


def cost_accounts(company: Any) -> Any:
    """Accounts a purchase can be booked on: expenses and (for equipment) assets.

    Args:
        company: The company.

    Returns:
        A queryset of active expense and fixed-asset accounts.
    """
    return (
        LedgerAccount.objects.filter(company=company, is_active=True)
        .filter(
            Q(type=LedgerAccount.Type.EXPENSE) | Q(type=LedgerAccount.Type.ASSET, code__lt="1000")
        )
        .order_by("code")
    )


class BillForm(StyledFormMixin, forms.ModelForm):
    """Header of a supplier bill."""

    class Meta:
        model = Bill
        fields: ClassVar = ["contact", "supplier_reference", "bill_date", "due_date", "notes"]
        widgets: ClassVar = {"bill_date": DateInput(), "due_date": DateInput()}
        labels: ClassVar = {"contact": "Supplier", "bill_date": "Bill date"}
        help_texts: ClassVar = {"due_date": "Leave empty to use the supplier's payment terms."}

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            company=company, is_supplier=True, is_active=True
        )

    def clean(self) -> dict[str, Any]:
        """Refuse a supplier invoice number that was already entered.

        Returns:
            The cleaned data.

        Raises:
            forms.ValidationError: For a duplicate bill.
        """
        data = super().clean() or {}
        contact, ref = data.get("contact"), data.get("supplier_reference")
        if contact and ref:
            dupes = Bill.objects.filter(
                company=self.company, contact=contact, supplier_reference=ref
            )
            if self.instance.pk:
                dupes = dupes.exclude(pk=self.instance.pk)
            if dupes.exists():
                raise forms.ValidationError(f"Bill {ref} from {contact} is already entered.")
        return data


class BillLineForm(StyledFormMixin, forms.ModelForm):
    """One cost line of a bill (amounts excluding VAT).

    Picking an item fills in the description, cost account, tax rate and
    amount. New lines start at 21% input VAT; every value stays editable.
    """

    class Meta:
        model = BillLine
        fields: ClassVar = ["item", "description", "expense_account", "tax_rate", "net_amount"]
        labels: ClassVar = {
            "item": "Item",
            "expense_account": "Account",
            "tax_rate": "VAT",
            "net_amount": "Excl. VAT",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        inst = self.instance
        item = self.fields["item"]
        item.queryset = Item.objects.filter(  # type: ignore[attr-defined]
            Q(company=company, is_active=True, is_purchased=True) | Q(pk=inst.item_id or 0)
        )
        item.empty_label = "—"  # type: ignore[attr-defined]
        item.required = False
        rate = self.fields["tax_rate"]
        rate.queryset = rates_for(company, "purchase", include=[inst.tax_rate_id])  # type: ignore[attr-defined]
        rate.required = True
        rate.empty_label = None  # type: ignore[attr-defined]
        if not inst.pk and "tax_rate" not in self.initial:
            self.initial["tax_rate"] = default_tax_rate(company, "P21").pk
        self.fields["expense_account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        for name in ("description", "expense_account", "net_amount"):
            self.fields[name].required = False
        self.fields["net_amount"].widget.attrs.update({"step": "0.01", "class": "input text-right"})

    def clean(self) -> dict[str, Any]:
        """Fill empty values from the picked item, then require the rest.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        item = data.get("item")
        if item is not None:
            if not data.get("description"):
                data["description"] = item.line_text
            if not data.get("expense_account") and item.expense_account_id:
                data["expense_account"] = item.expense_account
            if data.get("net_amount") is None and item.purchase_price is not None:
                data["net_amount"] = item.purchase_price
        for name, message in (
            ("description", "Enter a description or pick an item."),
            ("expense_account", "Pick an account."),
            ("net_amount", "Enter the amount."),
        ):
            if data.get(name) in (None, ""):
                self.add_error(name, message)
        return data


BillLineFormSet = inlineformset_factory(
    Bill, BillLine, form=BillLineForm, extra=1, can_delete=True, min_num=0
)


class ExpenseForm(StyledFormMixin, forms.ModelForm):
    """A receipt paid on the spot (amount including VAT)."""

    class Meta:
        model = Expense
        fields: ClassVar = [
            "date",
            "merchant",
            "description",
            "expense_account",
            "tax_rate",
            "gross_amount",
            "paid_from",
        ]
        widgets: ClassVar = {"date": DateInput()}
        labels: ClassVar = {
            "expense_account": "Account",
            "tax_rate": "VAT",
            "gross_amount": "Amount paid (incl. VAT)",
        }
        help_texts: ClassVar = {
            "tax_rate": "The VAT inside the amount is worked out for you.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        rate = self.fields["tax_rate"]
        rate.queryset = rates_for(company, "purchase", include=[self.instance.tax_rate_id])  # type: ignore[attr-defined]
        rate.required = True
        rate.empty_label = None  # type: ignore[attr-defined]
        if not self.instance.pk and "tax_rate" not in self.initial:
            self.initial["tax_rate"] = default_tax_rate(company, "P21").pk
        self.fields["expense_account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        self.fields["gross_amount"].widget.attrs.update({"step": "0.01", "min": "0.01"})


class PaymentForm(forms.Form):
    """Date a bill was paid."""

    date = forms.DateField(widget=DateInput(attrs={"class": "input h-8 w-40"}))
