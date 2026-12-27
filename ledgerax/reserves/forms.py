"""Forms of the tax set-aside screen."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django import forms

from ledgerax.bank.csv_import import normalise_iban
from ledgerax.bank.models import BankAccount
from ledgerax.reserves.models import ReserveSetting
from ledgerax.sales.payment_qr import is_valid_iban
from ledgerax.web.forms import StyledFormMixin


class SettingForm(StyledFormMixin, forms.ModelForm):
    """Where the tax money is kept."""

    class Meta:
        model = ReserveSetting
        fields = ("kind", "iban", "holder")
        labels: ClassVar = {"kind": "I keep it in"}
        help_texts: ClassVar = {
            "iban": "Your business savings account.",
            "holder": "As the bank knows it. Empty means the company name.",
        }

    def clean(self) -> dict[str, Any]:
        """Check the IBAN, and that it isn't the account the money comes from.

        Returns:
            The cleaned data, with the IBAN without spaces.
        """
        data: dict[str, Any] = super().clean() or {}
        iban = normalise_iban(data.get("iban") or "")
        if data.get("kind") == ReserveSetting.Kind.POT:
            data["iban"] = ""
            return data
        company = self.instance.company
        main = {normalise_iban(company.iban)} | {
            normalise_iban(b.iban)
            for b in BankAccount.objects.filter(company=company, ledger_account__system_key="bank")
        }
        if not is_valid_iban(iban):
            self.add_error("iban", "Enter a valid IBAN, or choose the virtual pot.")
        elif iban in main:
            self.add_error("iban", "This is the account the money comes from. Choose another one.")
        data["iban"] = iban
        return data


class MoveForm(StyledFormMixin, forms.Form):
    """An amount put aside or taken back."""

    amount = forms.DecimalField(
        label="Amount moved", max_digits=18, decimal_places=2, min_value=Decimal("0.01")
    )
    seen = forms.DecimalField(widget=forms.HiddenInput, max_digits=20, decimal_places=2)
