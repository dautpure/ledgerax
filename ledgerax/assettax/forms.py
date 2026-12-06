"""Forms for the property and vehicle registers."""

from __future__ import annotations

from typing import Any

from django import forms

from ledgerax.assettax.models import Property, PropertyAssessment, Vehicle
from ledgerax.crm.models import Contact
from ledgerax.tenancy.models import Company
from ledgerax.web.forms import DateInput, StyledFormMixin


def _suppliers(field: forms.Field, company: Company) -> None:
    """Limit a contact field to the company's suppliers.

    Args:
        field: The form field.
        company: The active company.
    """
    field.queryset = Contact.objects.filter(company=company, is_supplier=True)  # type: ignore[attr-defined]
    field.required = False


class PropertyForm(StyledFormMixin, forms.ModelForm):
    """Add or change a property in the register."""

    class Meta:
        model = Property
        fields = (
            "name",
            "address",
            "postal_code",
            "municipality",
            "kind",
            "role",
            "collector",
            "pays_in_instalments",
            "instalments",
            "owned_from",
            "owned_until",
            "notes",
        )
        widgets = {"owned_from": DateInput(), "owned_until": DateInput()}
        help_texts = {
            "role": "On 1 January. The owner pays the owner's part; for business premises "
            "the user also pays the user's part.",
            "owned_until": "OZB is due by whoever owns or uses it on 1 January, so the year "
            "you sell still has an assessment.",
        }

    def __init__(self, *args: Any, company: Company, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        _suppliers(self.fields["collector"], company)

    def clean(self) -> dict[str, Any]:
        """Check the dates are in order.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        start, end = data.get("owned_from"), data.get("owned_until")
        if start and end and end < start:
            self.add_error("owned_until", "Can't be before the start date.")
        return data


class AssessmentForm(StyledFormMixin, forms.ModelForm):
    """Enter the yearly municipal assessment of a property."""

    class Meta:
        model = PropertyAssessment
        fields = (
            "year",
            "assessment_date",
            "reference",
            "woz_value",
            "ozb_amount",
            "other_amount",
            "objection_filed",
        )
        widgets = {"assessment_date": DateInput()}
        help_texts = {
            "assessment_date": "The date printed on the assessment (dagtekening). The 6 weeks "
            "to object and the payment term count from here.",
            "woz_value": "The value on 1 January of the year before, from the WOZ decision.",
            "ozb_amount": "Owner's and user's part together.",
        }

    def __init__(self, *args: Any, prop: Property, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.prop = prop

    def clean(self) -> dict[str, Any]:
        """Refuse a second assessment for the same year.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        year = data.get("year")
        if not year:
            return data
        dupes = PropertyAssessment.objects.filter(estate=self.prop, year=year)
        if self.instance.pk:
            dupes = dupes.exclude(pk=self.instance.pk)
        if dupes.exists():
            self.add_error("year", f"The {year} assessment is already entered.")
        return data


class VehicleForm(StyledFormMixin, forms.ModelForm):
    """Add or change a vehicle in the register."""

    class Meta:
        model = Vehicle
        fields = (
            "plate",
            "description",
            "kind",
            "holding",
            "periods_start",
            "payment",
            "quarterly_amount",
            "disposed_on",
            "collector",
            "notes",
        )
        widgets = {"periods_start": DateInput(), "disposed_on": DateInput()}

    def __init__(self, *args: Any, company: Company, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        _suppliers(self.fields["collector"], company)

    def clean_plate(self) -> str:
        """Normalise the plate and refuse a duplicate.

        Returns:
            The plate in capitals without spaces or dashes.
        """
        plate = self.cleaned_data["plate"].upper().replace(" ", "").replace("-", "")
        dupes = Vehicle.objects.filter(company=self.company, plate=plate)
        if self.instance.pk:
            dupes = dupes.exclude(pk=self.instance.pk)
        if dupes.exists():
            raise forms.ValidationError("This vehicle is already in the register.")
        return plate

    def clean(self) -> dict[str, Any]:
        """Check the dates are in order.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        start, end = data.get("periods_start"), data.get("disposed_on")
        if start and end and end < start:
            self.add_error("disposed_on", "Can't be before the first period.")
        return data
