"""Forms for invoices, credit notes and their lines."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.forms import inlineformset_factory

from ledgerax.books.models import LedgerAccount
from ledgerax.books.vat import SALES_CODES
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine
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
    """One line of a draft invoice."""

    class Meta:
        model = InvoiceLine
        fields: ClassVar = ["description", "quantity", "unit_price", "vat_code", "revenue_account"]
        labels: ClassVar = {
            "unit_price": "Price",
            "vat_code": "VAT",
            "revenue_account": "Revenue account",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["vat_code"].choices = SALES_CODES  # type: ignore[attr-defined]
        account = self.fields["revenue_account"]
        account.queryset = LedgerAccount.objects.filter(  # type: ignore[attr-defined]
            company=company, type=LedgerAccount.Type.REVENUE, is_active=True
        )
        account.empty_label = "Automatic (by VAT code)"  # type: ignore[attr-defined]
        self.fields["quantity"].widget.attrs.update({"step": "0.01", "class": "input text-right"})
        self.fields["unit_price"].widget.attrs.update({"step": "0.01", "class": "input text-right"})


InvoiceLineFormSet = inlineformset_factory(
    Invoice, InvoiceLine, form=InvoiceLineForm, extra=1, can_delete=True, min_num=0
)


class PaymentForm(forms.Form):
    """Date a payment was received or refunded."""

    date = forms.DateField(widget=DateInput(attrs={"class": "input h-8 w-40"}))
