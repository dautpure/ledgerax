"""Forms for ledger accounts and manual journal entries."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, ClassVar

from django import forms
from django.forms import formset_factory

from ledgerax.books.models import LedgerAccount
from ledgerax.books.vat import VatCode
from ledgerax.web.forms import DateInput, StyledFormMixin


class LedgerAccountForm(StyledFormMixin, forms.ModelForm):
    """Add or edit an account in the chart."""

    class Meta:
        model = LedgerAccount
        fields: ClassVar = ["code", "name", "type", "default_vat_code", "is_active"]
        help_texts: ClassVar = {
            "code": "Account number, unique in this company (e.g. 4320).",
            "is_active": "Inactive accounts keep their history but can't get new postings.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        if self.instance.pk and self.instance.system_key:
            # The software relies on system accounts; keep their type and status.
            self.fields["type"].disabled = True
            self.fields["is_active"].disabled = True

    def clean_code(self) -> str:
        """Check the code is unique in the company.

        Returns:
            The stripped code.

        Raises:
            forms.ValidationError: If another account has the code.
        """
        code = self.cleaned_data["code"].strip()
        others = LedgerAccount.objects.filter(company=self.company, code=code)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError(f"Account {code} already exists.")
        return code


class EntryForm(StyledFormMixin, forms.Form):
    """Header of a manual journal entry."""

    date = forms.DateField(widget=DateInput(), initial=dt.date.today)
    description = forms.CharField(max_length=200)
    reference = forms.CharField(max_length=40, required=False)


class EntryLineForm(StyledFormMixin, forms.Form):
    """One line of a manual journal entry."""

    account = forms.ModelChoiceField(queryset=LedgerAccount.objects.none())
    description = forms.CharField(max_length=200, required=False)
    debit = forms.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal(0), required=False
    )
    credit = forms.DecimalField(
        max_digits=18, decimal_places=2, min_value=Decimal(0), required=False
    )
    vat_code = forms.ChoiceField(
        choices=[("", "—"), *VatCode.choices], required=False, label="VAT code"
    )

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = LedgerAccount.objects.filter(  # type: ignore[attr-defined]
            company=company, is_active=True
        )
        for name in ("debit", "credit"):
            self.fields[name].widget.attrs.update({"step": "0.01", "class": "input text-right"})

    def clean(self) -> dict[str, Any]:
        """Require exactly one of debit and credit on a filled-in line.

        Returns:
            The cleaned data.

        Raises:
            forms.ValidationError: If both or neither amount is given.
        """
        data = super().clean() or {}
        debit, credit = data.get("debit") or Decimal(0), data.get("credit") or Decimal(0)
        if data.get("account") and bool(debit) == bool(credit):
            raise forms.ValidationError("Enter either a debit or a credit amount.")
        data["debit"], data["credit"] = debit, credit
        return data


EntryLineFormSet = formset_factory(EntryLineForm, extra=2, min_num=2, validate_min=True)
