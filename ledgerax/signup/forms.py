"""Forms for self sign-up and for deciding on a request to join."""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.contrib.auth import password_validation

from ledgerax.signup.services import KvkMatch, find_company_by_kvk
from ledgerax.tenancy.models import Company, Membership
from ledgerax.users.models import User
from ledgerax.web.forms import StyledFormMixin


class SignupForm(StyledFormMixin, forms.Form):
    """Name, e-mail, password and KvK number of a person signing up.

    After validation, :attr:`match` holds the company that already uses the
    KvK number, or None when the number is new to Ledgerax.
    """

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(label="Work e-mail address")
    kvk_number = forms.CharField(
        label="KvK number",
        max_length=12,
        help_text="The 8-digit Chamber of Commerce number of your company.",
    )
    company_name = forms.CharField(
        max_length=200,
        required=False,
        help_text="Only needed when your company is new to Ledgerax.",
    )
    legal_form = forms.ChoiceField(choices=Company.LegalForm.choices, initial=Company.LegalForm.BV)
    password1 = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="At least 12 characters.",
    )
    password2 = forms.CharField(
        label="Repeat password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    #: Hidden from people; bots that fill every field are ignored.
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.match: KvkMatch | None = None

    def clean_email(self) -> str:
        """Refuse addresses that already have a working login.

        Returns:
            The lower-cased address.

        Raises:
            ValidationError: If the address already signs in to Ledgerax.
        """
        email = self.cleaned_data["email"].strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        pending = user is not None and not user.is_active and hasattr(user, "signup")
        if user is not None and not pending:
            raise forms.ValidationError(
                "This address already has a Ledgerax login. Sign in instead, "
                "or ask your customer admin to invite you."
            )
        return email

    def clean_kvk_number(self) -> str:
        """Accept 8 digits, ignoring spaces and dots.

        Returns:
            The digits.

        Raises:
            ValidationError: If it isn't 8 digits.
        """
        kvk = re.sub(r"[\s.]", "", self.cleaned_data["kvk_number"])
        if not re.fullmatch(r"\d{8}", kvk):
            raise forms.ValidationError("A KvK number has 8 digits.")
        return kvk

    def clean(self) -> dict[str, Any]:
        """Check the passwords and whether the KvK number is already known.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "The passwords don't match.")
        elif p1:
            probe = User(
                email=data.get("email", ""),
                first_name=data.get("first_name", ""),
                last_name=data.get("last_name", ""),
            )
            try:
                password_validation.validate_password(p1, probe)
            except forms.ValidationError as error:
                self.add_error("password1", error)
        kvk = data.get("kvk_number")
        if kvk:
            self.match = find_company_by_kvk(kvk)
            if self.match is None and not data.get("company_name", "").strip():
                self.add_error(
                    "company_name",
                    "This KvK number is new to Ledgerax. Enter your company name to start "
                    "a new account.",
                )
        return data


class JoinDecisionForm(StyledFormMixin, forms.Form):
    """Which companies the person may see, and with which role."""

    companies = forms.MultipleChoiceField(
        label="Give access to",
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    role = forms.ChoiceField(
        choices=Membership.Role.choices,
        initial=Membership.Role.MEMBER,
        help_text="Owner: everything. Member: day-to-day bookkeeping. Accountant: also payroll "
        "and year-end, or only looking. Read-only: can look, not change, no payroll.",
    )

    def __init__(self, *args: Any, companies: list[Company], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field: forms.MultipleChoiceField = self.fields["companies"]  # type: ignore[assignment]
        field.choices = [(str(c.pk), c.name) for c in companies]
        self.fields["companies"].widget.attrs["class"] = "checkbox"

    def company_ids(self) -> list[int]:
        """Return the ticked company ids.

        Returns:
            Company ids.
        """
        return [int(pk) for pk in self.cleaned_data.get("companies") or []]
