"""Forms for ledger accounts and manual journal entries."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, ClassVar

from django import forms
from django.forms import formset_factory

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.vat import OSS_CODES, RULES, VatCode
from ledgerax.web.forms import DateInput, StyledFormMixin


def treatment_choices(*, oss: bool = False) -> list[tuple[str, list[tuple[str, str]]]]:
    """VAT treatments grouped by side, for the tax rate form.

    Args:
        oss: Include the one-stop-shop treatments. Those rates belong to a
            country and are added on the OSS screen, not here.

    Returns:
        Grouped choices: sales treatments, then purchase treatments.
    """
    groups: dict[str, list[tuple[str, str]]] = {"Sales": [], "Purchases": []}
    for code in VatCode:
        if code.value in OSS_CODES and not oss:
            continue
        r = RULES[code.value]
        label = f"{code.label}{f' (box {r.box})' if r.box else ''}"
        groups["Sales" if r.side == "sales" else "Purchases"].append((code.value, label))
    return list(groups.items())


class TaxRateForm(StyledFormMixin, forms.ModelForm):
    """Add or edit a company tax rate."""

    class Meta:
        model = TaxRate
        fields: ClassVar = ["name", "treatment", "rate", "invoice_note", "is_active"]
        labels: ClassVar = {"rate": "Rate (%)", "treatment": "VAT treatment"}
        help_texts: ClassVar = {
            "name": "Shown in pickers and on invoices, e.g. “21% high rate”.",
            "treatment": "Decides the VAT return box, reverse charge and ledger accounts. "
            "For a new percentage on sales, pick “Other rate”.",
            "invoice_note": "Printed on the invoice when this rate is used.",
            "is_active": "Inactive rates are hidden from new lines; past documents keep them.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["treatment"].choices = treatment_choices(  # type: ignore[attr-defined]
            oss=bool(self.instance.country)
        )
        self.fields["rate"].widget.attrs.update({"step": "0.01", "min": "0", "max": "100"})
        if self.instance.pk and self.instance.is_system:
            # The starting rates stand for one treatment each.
            self.fields["treatment"].disabled = True
        if self.instance.country:
            # A one-stop-shop rate is one country's percentage; add a new one when it changes.
            self.fields["treatment"].disabled = True
            self.fields["rate"].disabled = True

    def clean_name(self) -> str:
        """Check the name is unique in the company.

        Returns:
            The stripped name.

        Raises:
            forms.ValidationError: If another rate has this name.
        """
        name = self.cleaned_data["name"].strip()
        others = TaxRate.objects.filter(company=self.company, name__iexact=name)
        if self.instance.pk:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise forms.ValidationError("Another rate already has this name.")
        return name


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
