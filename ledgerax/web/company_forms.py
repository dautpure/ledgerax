"""Form for the company details screen."""

from __future__ import annotations

from typing import ClassVar

from django import forms

from ledgerax.tenancy.models import Company
from ledgerax.web.forms import StyledFormMixin


class CompanyDetailsForm(StyledFormMixin, forms.ModelForm):
    """Edit the details printed on invoices."""

    class Meta:
        model = Company
        fields: ClassVar = [
            "name",
            "kvk_number",
            "vat_number",
            "address_line",
            "postal_code",
            "city",
            "email",
            "iban",
        ]


class CompanyForm(StyledFormMixin, forms.ModelForm):
    """Edit a company from the Companies screen: identity, year and invoice details."""

    class Meta:
        model = Company
        fields: ClassVar = [
            "name",
            "legal_form",
            "kvk_number",
            "vat_number",
            "fiscal_year_start_month",
            "address_line",
            "postal_code",
            "city",
            "email",
            "iban",
        ]
        widgets: ClassVar = {
            "fiscal_year_start_month": forms.Select(
                choices=[(m, f"{m:02d}") for m in range(1, 13)]
            ),
        }
        labels: ClassVar = {"fiscal_year_start_month": "Financial year starts in month"}

    def clean_name(self) -> str:
        """Refuse a name already used by another company in the account.

        Returns:
            The name.

        Raises:
            ValidationError: If the account already has a company with that name.
        """
        name = self.cleaned_data["name"].strip()
        others = Company.objects.filter(account_id=self.instance.account_id, name__iexact=name)
        if others.exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another company in your account already has this name.")
        return name


class NewCompanyForm(CompanyForm):
    """Add a company, optionally owned by an existing one in the account."""

    class Meta(CompanyForm.Meta):
        fields: ClassVar = [*CompanyForm.Meta.fields, "parent", "ownership_percentage"]
        labels: ClassVar = {
            **CompanyForm.Meta.labels,
            "parent": "Owned by (parent company)",
        }

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        field = self.fields["parent"]
        field.queryset = Company.objects.filter(  # type: ignore[attr-defined]
            account_id=self.instance.account_id
        )
        field.empty_label = "None (top of the group)"  # type: ignore[attr-defined]

    def clean(self) -> dict[str, object]:
        """Drop the percentage when there is no parent.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        if not data.get("parent"):
            data["ownership_percentage"] = None
            self.instance.ownership_percentage = None
        return data


class CompanyLinkForm(StyledFormMixin, forms.ModelForm):
    """Set which company owns this one, and for what share.

    The parent list holds the other companies in the same account, minus the
    company itself and its own subsidiaries (which would make a loop).
    """

    class Meta:
        model = Company
        fields: ClassVar = ["parent", "ownership_percentage"]
        labels: ClassVar = {"parent": "Owned by (parent company)"}
        help_texts: ClassVar = {
            "parent": "Leave empty for a topmost company, such as your holding.",
            "ownership_percentage": "For example 100 for a wholly owned werk-BV.",
        }

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        company: Company = self.instance
        excluded = {company.pk, *company.descendant_ids()}
        field = self.fields["parent"]
        field.queryset = Company.objects.filter(  # type: ignore[attr-defined]
            account_id=company.account_id
        ).exclude(pk__in=excluded)
        field.empty_label = "None (top of the group)"  # type: ignore[attr-defined]
        pct = self.fields["ownership_percentage"]
        pct.widget.attrs.update(
            {"min": "0.01", "max": "100", "step": "0.01", "inputmode": "decimal"}
        )

    def clean(self) -> dict[str, object]:
        """Drop the percentage when the parent is cleared.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        if not data.get("parent"):
            data["ownership_percentage"] = None
            self.instance.ownership_percentage = None
        return data
