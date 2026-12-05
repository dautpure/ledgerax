"""Forms for customers, suppliers and contact people."""

from __future__ import annotations

from typing import ClassVar

from django import forms

from ledgerax.crm.models import Contact, ContactPerson
from ledgerax.web.forms import StyledFormMixin


class ContactForm(StyledFormMixin, forms.ModelForm):
    """Create or edit a customer or supplier."""

    class Meta:
        model = Contact
        fields: ClassVar = [
            "name",
            "is_customer",
            "is_supplier",
            "email",
            "phone",
            "address_line",
            "postal_code",
            "city",
            "country",
            "kvk_number",
            "vat_number",
            "payment_terms_days",
            "hourly_rate",
            "notes",
            "is_active",
        ]
        help_texts: ClassVar = {
            "country": "Two-letter code, e.g. NL, DE, BE. Decides the default VAT treatment.",
            "vat_number": "Needed for reverse-charged invoices to EU businesses.",
            "hourly_rate": "Used for new timesheet entries.",
            "is_active": "Untick to archive: it stays in the books but is hidden from pickers.",
        }

    def clean_country(self) -> str:
        """Upper-case and check the two-letter country code.

        Returns:
            The country code.

        Raises:
            forms.ValidationError: If it isn't two letters.
        """
        value = (self.cleaned_data.get("country") or "NL").strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise forms.ValidationError("Use a two-letter country code such as NL or DE.")
        return value


class ContactPersonForm(StyledFormMixin, forms.ModelForm):
    """Add a person at a customer or supplier."""

    class Meta:
        model = ContactPerson
        fields: ClassVar = ["name", "role", "email", "phone", "is_primary"]
