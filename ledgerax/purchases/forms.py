"""Forms for bills and expenses."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory

from ledgerax.books.models import LedgerAccount
from ledgerax.books.vat import PURCHASE_CODES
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
    """One cost line of a bill (amounts excluding VAT)."""

    class Meta:
        model = BillLine
        fields: ClassVar = ["description", "expense_account", "vat_code", "net_amount"]
        labels: ClassVar = {
            "expense_account": "Account",
            "vat_code": "VAT",
            "net_amount": "Excl. VAT",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["vat_code"].choices = PURCHASE_CODES  # type: ignore[attr-defined]
        self.fields["expense_account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        self.fields["net_amount"].widget.attrs.update({"step": "0.01", "class": "input text-right"})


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
            "vat_code",
            "gross_amount",
            "paid_from",
        ]
        widgets: ClassVar = {"date": DateInput()}
        labels: ClassVar = {
            "expense_account": "Account",
            "vat_code": "VAT",
            "gross_amount": "Amount paid (incl. VAT)",
        }
        help_texts: ClassVar = {
            "vat_code": "The VAT inside the amount is worked out for you.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["vat_code"].choices = PURCHASE_CODES  # type: ignore[attr-defined]
        self.fields["expense_account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        self.fields["gross_amount"].widget.attrs.update({"step": "0.01", "min": "0.01"})


class PaymentForm(forms.Form):
    """Date a bill was paid."""

    date = forms.DateField(widget=DateInput(attrs={"class": "input h-8 w-40"}))
