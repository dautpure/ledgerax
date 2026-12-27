"""Forms for customers, suppliers and contact people."""

from __future__ import annotations

from typing import Any, ClassVar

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
            "payment_terms_basis",
            "credit_limit",
            "invoice_language",
            "hourly_rate",
            "notes",
            "is_active",
        ]
        help_texts: ClassVar = {
            "country": "Two-letter code, e.g. NL, DE, BE. Decides the default VAT treatment.",
            "vat_number": "Needed for reverse-charged invoices to EU businesses.",
            "payment_terms_days": "Used when an invoice or bill has no due date of its own. "
            "Between businesses 30 days is normal and 60 the usual maximum; a large company must "
            "pay a small one within 30.",
            "credit_limit": "Most they may owe you at one time, incl. VAT. You get a warning "
            "above it; you can still invoice.",
            "invoice_language": "Automatic is Dutch in the Netherlands and English "
            "elsewhere. Your own line texts are not translated.",
            "hourly_rate": "Used for new timesheet entries.",
            "is_active": "Untick to archive: it stays in the books but is hidden from pickers.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["invoice_language"].choices = [  # type: ignore[attr-defined]
            ("", "Automatic (by country)"),
            *Contact.Language.choices,
        ]
        self.fields["payment_terms_basis"].required = False
        self.fields["credit_limit"].widget.attrs.update({"step": "0.01", "min": "0"})

    def clean_payment_terms_basis(self) -> str:
        """Fall back to counting from the invoice date when nothing was picked.

        Returns:
            The basis.
        """
        return self.cleaned_data.get("payment_terms_basis") or Contact.TermsBasis.INVOICE_DATE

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
