"""Forms for the owner screens."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django import forms

from ledgerax.owner.models import BvConversion, HoursEntry, IncomeTaxYear, PrivateUse
from ledgerax.tenancy.models import Company, Membership
from ledgerax.users.models import User
from ledgerax.web.forms import DateInput, StyledFormMixin


def company_people(company: Company) -> Any:
    """People with a role in the company, for the "entrepreneur" pickers.

    Args:
        company: The business.

    Returns:
        A queryset of users.
    """
    ids = Membership.objects.filter(company=company).values_list("user_id", flat=True)
    return User.objects.filter(pk__in=ids).order_by("email")


class IncomeTaxForm(StyledFormMixin, forms.ModelForm):
    """The owner's inputs for a year's income tax estimate."""

    class Meta:
        model = IncomeTaxYear
        fields = (
            "owner",
            "profit_share",
            "starter",
            "job_hours",
            "wages",
            "wage_tax_withheld",
            "other_income",
            "personal_deductions",
            "non_deductible",
            "other_adjustments",
            "provisional_paid",
            "notes",
        )

    def __init__(self, *args: Any, company: Company, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["owner"].queryset = company_people(company)  # type: ignore[attr-defined]
        if company.legal_form == Company.LegalForm.EENMANSZAAK:
            self.fields["profit_share"].widget = forms.HiddenInput()


class HoursEntryForm(StyledFormMixin, forms.ModelForm):
    """Log business hours that are not client work."""

    class Meta:
        model = HoursEntry
        fields = ("date", "hours", "activity", "description")
        widgets = {"date": DateInput()}

    def clean_hours(self) -> Decimal:
        """Allow 0.25 to 24 hours.

        Returns:
            The hours.

        Raises:
            forms.ValidationError: Outside that range.
        """
        hours = self.cleaned_data["hours"]
        if not Decimal("0.25") <= hours <= 24:
            raise forms.ValidationError("Enter between 0.25 and 24 hours.")
        return hours


class MovementForm(StyledFormMixin, forms.Form):
    """A private withdrawal or deposit in cash or from a bank without statement import."""

    KIND_CHOICES = (
        ("withdrawal", "Withdrawal: money taken out for private use"),
        ("deposit", "Deposit: private money put into the business"),
    )
    VIA_CHOICES = (
        ("cash", "Cash (kas)"),
        ("bank", "Bank, without a statement import"),
    )

    date = forms.DateField(initial=dt.date.today, widget=DateInput())
    kind = forms.ChoiceField(choices=KIND_CHOICES, label="Type")
    amount = forms.DecimalField(max_digits=18, decimal_places=2, min_value=Decimal("0.01"))
    via = forms.ChoiceField(choices=VIA_CHOICES, label="Paid in or out by")
    description = forms.CharField(max_length=200, required=False)


class PrivateUseForm(StyledFormMixin, forms.ModelForm):
    """Private use of the car and phone in one year."""

    class Meta:
        model = PrivateUse
        fields = (
            "car_list_price",
            "car_zero_emission",
            "car_months",
            "car_over_500_km",
            "car_own_contribution",
            "car_vat_deducted",
            "car_vat_by_log",
            "car_vat_input",
            "car_first_use_year",
            "phone_private_percent",
            "other_private_use",
        )

    def clean_car_months(self) -> int:
        """Allow 0 to 12 months.

        Returns:
            The months.

        Raises:
            forms.ValidationError: Above 12.
        """
        months = self.cleaned_data["car_months"]
        if months > 12:
            raise forms.ValidationError("A year has 12 months.")
        return months

    def clean_phone_private_percent(self) -> Decimal:
        """Allow 0 to 100 percent.

        Returns:
            The percentage.

        Raises:
            forms.ValidationError: Outside that range.
        """
        pct = self.cleaned_data["phone_private_percent"]
        if not 0 <= pct <= 100:
            raise forms.ValidationError("Enter a percentage from 0 to 100.")
        return pct


class ConversionForm(StyledFormMixin, forms.ModelForm):
    """The plan to move the business into a BV."""

    class Meta:
        model = BvConversion
        fields = (
            "target",
            "conversion_date",
            "method",
            "share_capital",
            "intent_filed_on",
            "deed_signed_on",
            "notes",
        )
        widgets = {
            "conversion_date": DateInput(),
            "intent_filed_on": DateInput(),
            "deed_signed_on": DateInput(),
        }

    def __init__(self, *args: Any, company: Company, targets: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["target"].queryset = targets  # type: ignore[attr-defined]
        if self.instance.is_carried:
            for name in ("target", "conversion_date", "share_capital"):
                self.fields[name].disabled = True
