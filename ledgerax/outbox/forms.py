"""The form where the user checks an e-mail before it goes out."""

from __future__ import annotations

import uuid
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from ledgerax.crm.models import Contact
from ledgerax.outbox.services import Draft
from ledgerax.web.forms import StyledFormMixin

#: Most addresses that can get a copy.
MAX_CC = 4


def known_addresses(contact: Contact) -> list[str]:
    """Addresses of a customer and the people there, the likeliest first.

    Args:
        contact: The customer.

    Returns:
        The addresses without duplicates.
    """
    people = contact.people.exclude(email="").values_list("email", flat=True)
    return list(dict.fromkeys(a for a in (contact.email, *people) if a))


class EmailForm(StyledFormMixin, forms.Form):
    """Recipient, subject and text of one e-mail.

    Attributes:
        suggestions: Known addresses of the customer, for the picker.
    """

    to = forms.EmailField(
        label="To", max_length=254, widget=forms.EmailInput(attrs={"list": "known-addresses"})
    )
    cc = forms.CharField(
        label="Copy to (cc)",
        required=False,
        max_length=1000,
        help_text=f"Up to {MAX_CC} addresses, separated by commas. The customer sees them.",
    )
    subject = forms.CharField(max_length=200)
    body = forms.CharField(label="Text", max_length=5000, widget=forms.Textarea(attrs={"rows": 14}))
    save_address = forms.BooleanField(
        label="Save this address with the customer", required=False, initial=True
    )
    copy_to_me = forms.BooleanField(label="Send me a copy", required=False)
    key = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args: Any, draft: Draft, **kwargs: Any) -> None:
        contact = draft.document.contact
        self.suggestions = known_addresses(contact)
        kwargs["initial"] = {
            "to": self.suggestions[0] if self.suggestions else "",
            "subject": draft.subject,
            "body": draft.body,
            "key": uuid.uuid4(),
            **(kwargs.get("initial") or {}),
        }
        super().__init__(*args, **kwargs)
        if contact.email:
            del self.fields["save_address"]

    def clean_subject(self) -> str:
        """Keep the subject on one line.

        Returns:
            The subject.
        """
        return " ".join(self.cleaned_data["subject"].split())

    def clean_cc(self) -> list[str]:
        """Split and check the copy addresses.

        Returns:
            The addresses without duplicates.

        Raises:
            ValidationError: For a mistyped address or too many.
        """
        text = self.cleaned_data["cc"].replace(";", ",")
        found = list(dict.fromkeys(a.strip() for a in text.split(",") if a.strip()))
        for address in found:
            try:
                validate_email(address)
            except ValidationError:
                raise ValidationError(f"“{address}” is not an e-mail address.") from None
        if len(found) > MAX_CC:
            raise ValidationError(f"Use at most {MAX_CC} addresses.")
        return found
