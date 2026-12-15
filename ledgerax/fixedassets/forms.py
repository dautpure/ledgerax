"""Form for the fixed asset register."""

from __future__ import annotations

from typing import Any

from django import forms

from ledgerax.books.models import LedgerAccount
from ledgerax.fixedassets.models import FixedAsset
from ledgerax.tenancy.models import Company
from ledgerax.web.forms import DateInput, StyledFormMixin


class FixedAssetForm(StyledFormMixin, forms.ModelForm):
    """Add or change an asset in the register."""

    class Meta:
        model = FixedAsset
        fields = (
            "name",
            "ledger_account",
            "purchase_date",
            "cost",
            "residual_value",
            "useful_life_years",
            "kia_eligible",
            "disposed_on",
            "notes",
        )
        widgets = {"purchase_date": DateInput(), "disposed_on": DateInput()}
        help_texts = {
            "ledger_account": "The account the purchase was booked on, e.g. 0210 Computers.",
            "useful_life_years": "Computers usually 3 to 5 years, furniture 5 to 10, a van 5. "
            "For tax, at most 20% of the cost may be written off per year.",
            "residual_value": "What it will still be worth at the end, often zero.",
        }

    def __init__(self, *args: Any, company: Company, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["ledger_account"].queryset = LedgerAccount.objects.filter(  # type: ignore[attr-defined]
            company=company, type=LedgerAccount.Type.ASSET, code__lt="1000", is_active=True
        )

    def clean(self) -> dict[str, Any]:
        """Check the residual value and the dates.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        cost, residual = data.get("cost"), data.get("residual_value")
        if cost is not None and residual is not None and residual >= cost:
            self.add_error("residual_value", "The residual value must be below the price.")
        bought, gone = data.get("purchase_date"), data.get("disposed_on")
        if bought and gone and gone < bought:
            self.add_error("disposed_on", "This is before the purchase date.")
        return data
