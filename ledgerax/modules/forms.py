"""Form for filing a service request."""

from __future__ import annotations

from django import forms

from ledgerax.modules.rules import MODULES
from ledgerax.tenancy.models import Company
from ledgerax.web.forms import StyledFormMixin


class ServiceRequestForm(StyledFormMixin, forms.Form):
    """Ask Ledgerax support for something, such as a module for one company."""

    company = forms.ModelChoiceField(
        queryset=Company.objects.none(),
        empty_label=None,
        help_text="The company ID is sent along, so support knows exactly which company.",
    )
    module = forms.ChoiceField(
        label="Module you need",
        required=False,
        choices=[("", "Something else"), *((m.code, m.label) for m in MODULES)],
    )
    subject = forms.CharField(max_length=150)
    message = forms.CharField(
        widget=forms.Textarea,
        required=False,
        help_text="What do you need it for? For example: my eenmanszaak also files annual "
        "accounts for the bank.",
    )

    def __init__(self, *args: object, companies: list[Company], **kwargs: object) -> None:
        """Limit the company list to the ones the user can open.

        Args:
            *args: Passed to ``Form``.
            companies: Companies the user can see.
            **kwargs: Passed to ``Form``.
        """
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        field = self.fields["company"]
        field.queryset = Company.objects.filter(  # type: ignore[attr-defined]
            pk__in=[c.pk for c in companies]
        )
        field.label_from_instance = lambda c: f"{c.name} ({c.reference})"  # type: ignore[attr-defined]
