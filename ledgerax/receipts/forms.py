"""Forms for the receipt inbox: upload, review (header and VAT lines), reject."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django import forms
from django.forms import formset_factory

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.tax import rates_for
from ledgerax.purchases.forms import cost_accounts
from ledgerax.purchases.models import Expense
from ledgerax.receipts.models import Receipt
from ledgerax.web.forms import DateInput, StyledFormMixin


class ReviewForm(StyledFormMixin, forms.ModelForm):
    """The details read from a receipt, as people correct them."""

    class Meta:
        model = Receipt
        fields: ClassVar = [
            "supplier_name",
            "receipt_date",
            "total",
            "number",
            "supplier_vat",
            "supplier_kvk",
            "due_date",
        ]
        widgets: ClassVar = {"receipt_date": DateInput(), "due_date": DateInput()}
        labels: ClassVar = {"total": "Total including VAT", "due_date": "Due date (bills)"}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in ("supplier_name", "receipt_date", "total"):
            self.fields[name].required = True


class LineForm(StyledFormMixin, forms.Form):
    """One VAT line of a receipt."""

    description = forms.CharField(max_length=300, required=False)
    net = forms.DecimalField(label="Excl. VAT", max_digits=18, decimal_places=2)
    vat = forms.DecimalField(label="VAT", max_digits=18, decimal_places=2, initial=Decimal("0.00"))
    tax_rate = forms.ModelChoiceField(queryset=TaxRate.objects.none(), label="VAT rate")
    account = forms.ModelChoiceField(queryset=LedgerAccount.objects.none(), label="Cost account")

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["tax_rate"].queryset = rates_for(company, "purchase")  # type: ignore[attr-defined]
        self.fields["account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        self.fields["account"].label_from_instance = lambda a: f"{a.code} {a.name}"  # type: ignore[attr-defined]


LineFormSet = formset_factory(LineForm, extra=0, min_num=1, validate_min=True, can_delete=True)


class BookForm(StyledFormMixin, forms.Form):
    """How to book a checked receipt."""

    kind = forms.ChoiceField(
        label="Book as",
        choices=[
            (Receipt.BookedAs.EXPENSE, "Expense: already paid"),
            (Receipt.BookedAs.BILL, "Bill: still to pay"),
        ],
    )
    paid_from = forms.ChoiceField(
        label="Paid from", choices=Expense.PaidFrom.choices, required=False
    )
    confirmed = forms.BooleanField(
        label="I checked the highlighted fields against the receipt", required=False
    )


class RejectForm(StyledFormMixin, forms.Form):
    """Why a receipt is taken out of the inbox."""

    REASONS: ClassVar = [
        ("Private purchase", "Private purchase"),
        ("Duplicate", "Duplicate"),
        ("Not a receipt", "Not a receipt"),
        ("Other", "Other"),
    ]
    reason = forms.ChoiceField(choices=REASONS)


def lines_initial(receipt: Receipt) -> list[dict[str, Any]]:
    """Initial values for the line formset from the receipt's stored lines.

    Args:
        receipt: The receipt.

    Returns:
        One dict per line.
    """
    return [
        {
            "description": ln.get("description", ""),
            "net": ln.get("net") or None,
            "vat": ln.get("vat") or "0.00",
            "tax_rate": ln.get("tax_rate"),
            "account": ln.get("account"),
        }
        for ln in (receipt.lines or [])
    ] or [{"description": "", "net": None, "vat": "0.00"}]


def lines_from(formset: Any) -> list[dict[str, Any]]:
    """Receipt lines (as stored) from a valid line formset.

    Args:
        formset: A bound, valid :data:`LineFormSet`.

    Returns:
        The lines, without deleted ones.
    """
    out = []
    for form in formset.forms:
        data = form.cleaned_data
        if not data or data.get("DELETE"):
            continue
        rate = data["tax_rate"]
        out.append(
            {
                "description": data.get("description", ""),
                "vat_rate": str(rate.rate.normalize()) if rate else "",
                "net": str(data["net"]),
                "vat": str(data["vat"] or Decimal("0.00")),
                "tax_rate": rate.pk if rate else None,
                "account": data["account"].pk if data.get("account") else None,
            }
        )
    return out
