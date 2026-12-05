"""Form for time entries."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django import forms

from ledgerax.crm.models import Contact
from ledgerax.timesheets.models import TimeEntry
from ledgerax.web.forms import DateInput, StyledFormMixin


class TimeEntryForm(StyledFormMixin, forms.ModelForm):
    """Record or change hours worked for a customer."""

    hourly_rate = forms.DecimalField(
        max_digits=18,
        decimal_places=2,
        min_value=Decimal(0),
        required=False,
        help_text="Leave empty to use the customer's default rate.",
    )

    class Meta:
        model = TimeEntry
        fields: ClassVar = ["date", "contact", "hours", "description", "hourly_rate", "billable"]
        widgets: ClassVar = {"date": DateInput()}
        labels: ClassVar = {"contact": "Customer"}
        help_texts: ClassVar = {"hours": "Decimal hours: 1.5 is one and a half hours."}

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            company=company, is_customer=True, is_active=True
        )
        self.fields["hours"].widget.attrs.update({"step": "0.25", "min": "0.25", "max": "24"})

    def clean_hours(self) -> Decimal:
        """Check the hours are between a quarter of an hour and 24.

        Returns:
            The hours.

        Raises:
            forms.ValidationError: If out of range.
        """
        value = self.cleaned_data["hours"]
        if not Decimal("0") < value <= Decimal("24"):
            raise forms.ValidationError("Enter between 0 and 24 hours.")
        return value

    def clean(self) -> dict[str, Any]:
        """Fill in the customer's default rate when none was given.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        if data.get("hourly_rate") is None and data.get("contact") is not None:
            data["hourly_rate"] = data["contact"].default_rate
        return data
