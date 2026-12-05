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
