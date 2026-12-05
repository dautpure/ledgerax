"""Forms for the Vpb estimate, fiscal unity, shareholders and dividends."""

from __future__ import annotations

from typing import Any

from django import forms

from ledgerax.corporate.models import Dividend, Shareholder, VpbEstimate
from ledgerax.tenancy.models import Company
from ledgerax.web.forms import DateInput, StyledFormMixin


class VpbEstimateForm(StyledFormMixin, forms.ModelForm):
    """The user's tax corrections on top of the ledger figures."""

    class Meta:
        model = VpbEstimate
        fields = ("non_deductible", "other_adjustments", "loss_offset", "provisional_paid", "notes")


class FiscalUnityForm(StyledFormMixin, forms.Form):
    """Set up a Vpb fiscal unity of a holding with its subsidiaries."""

    start_year = forms.IntegerField(min_value=2000, max_value=2100, label="First year")
    members = forms.ModelMultipleChoiceField(
        queryset=Company.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        help_text="Subsidiaries owned for at least 95%.",
    )

    def __init__(self, *args: Any, subsidiaries: list[Company], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["members"].queryset = Company.objects.filter(  # type: ignore[attr-defined]
            pk__in=[c.pk for c in subsidiaries]
        )
        self.fields["members"].widget.attrs = {"class": "checkbox"}


class ShareholderForm(StyledFormMixin, forms.ModelForm):
    """Add or change a shareholder in the register."""

    class Meta:
        model = Shareholder
        fields = ("name", "holding", "percentage", "address", "is_director")

    def __init__(self, *args: Any, companies: list[Company], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["holding"].queryset = Company.objects.filter(  # type: ignore[attr-defined]
            pk__in=[c.pk for c in companies]
        )
        self.fields["holding"].required = False


class DividendForm(StyledFormMixin, forms.ModelForm):
    """Propose a dividend (a draft until it is booked)."""

    class Meta:
        model = Dividend
        fields = (
            "fiscal_year",
            "gross_amount",
            "decision_date",
            "payable_date",
            "liquidity_confirmed",
            "notes",
        )
        widgets = {"decision_date": DateInput(), "payable_date": DateInput()}
        help_texts = {
            "decision_date": "The date of the shareholders' resolution; the dividend is "
            "booked on this date.",
            "payable_date": "When it is paid or credited. The dividend tax return is due one "
            "month later.",
            "liquidity_confirmed": "The board must refuse a payout if it knows the company "
            "then can't pay its debts (uitkeringstoets, art. 2:216 BW).",
        }

    def clean(self) -> dict[str, Any]:
        """Check the payment date is not before the resolution.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        dec, pay = data.get("decision_date"), data.get("payable_date")
        if dec and pay and pay < dec:
            self.add_error("payable_date", "Can't be before the resolution date.")
        return data
