"""Form for the company details screen."""

from __future__ import annotations

from typing import ClassVar

from django import forms

from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.status import scheme_of, status_on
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


#: The module switches, in the order the form asks them.
SWITCH_FIELDS = [
    "has_employees",
    "sells_to_customers",
    "vat_status",
    "uses_timesheets",
    "has_property_vehicles",
]

YES_NO = [("yes", "Yes"), ("no", "No")]


class CompanyForm(StyledFormMixin, forms.ModelForm):
    """Edit a company from the Companies screen: identity, legal form, modules and invoice details.

    The legal form and the switches decide which modules the company sees
    (:mod:`ledgerax.modules.rules`). Switching something off hides it; the
    data stays.
    """

    class Meta:
        model = Company
        fields: ClassVar = [
            "name",
            "legal_form",
            "kvk_number",
            "vat_number",
            "fiscal_year_start_month",
            *SWITCH_FIELDS,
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
            "legal_form": forms.RadioSelect,
            "vat_status": forms.RadioSelect,
        }
        labels: ClassVar = {
            "fiscal_year_start_month": "Financial year starts in month",
            "has_employees": "Has employees",
            "sells_to_customers": "Sells to customers",
            "uses_timesheets": "Bills hours with timesheets",
            "has_property_vehicles": "Owns property or vehicles",
        }
        help_texts: ClassVar = {
            "has_employees": "Staff on the payroll, a director-shareholder (DGA) with a salary "
            "included. Turns on the Payroll section.",
            "sells_to_customers": "Customers, products, invoices and credit notes. A pure "
            "holding may have none.",
            "uses_timesheets": "Hours per customer that turn into invoices. For a sole trader "
            "they also count towards the 1,225-hour test.",
            "has_property_vehicles": "OZB property tax and road tax registers with their "
            "deadlines.",
        }

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        if self.instance.pk:
            # With KOR dates on file, show the status that applies today.
            self.initial["vat_status"] = status_on(self.instance)

    def clean_vat_status(self) -> str:
        """Keep the switch in line with the KOR dates once those are known.

        Returns:
            The status.

        Raises:
            ValidationError: If the choice contradicts the KOR dates.
        """
        value = self.cleaned_data["vat_status"]
        none = Company.VatStatus.NONE
        if not self.instance.pk or none in (value, self.initial["vat_status"]):
            return value
        scheme = scheme_of(self.instance)
        if scheme and scheme.kor_from and value != self.initial["vat_status"]:
            raise forms.ValidationError(
                "The KOR dates decide this. Change them under VAT → KOR (small business scheme)."
            )
        return value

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
    """Add a company, optionally owned by an existing one in the account.

    "Has employees" must be answered: a BV may or may not have staff, so
    Ledgerax doesn't guess. The other switches start from the legal form's
    defaults (:func:`ledgerax.modules.rules.defaults_for`).
    """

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
        self.fields["has_employees"] = forms.TypedChoiceField(
            label="Does it have employees?",
            choices=YES_NO,
            coerce=lambda v: v == "yes",
            widget=forms.RadioSelect,
            help_text=self.fields["has_employees"].help_text,
            error_messages={"required": "Answer this: a BV can have employees or none."},
        )
        if not self.is_bound:
            from ledgerax.modules.rules import defaults_for

            self.initial.update(defaults_for(self.instance.legal_form))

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
