"""Forms for quotes, their lines and the client's decision."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory

from ledgerax.crm.models import Contact
from ledgerax.quotes.models import Quote, QuoteLine
from ledgerax.sales.forms import InvoiceLineForm
from ledgerax.web.forms import DateInput, StyledFormMixin


class QuoteForm(StyledFormMixin, forms.ModelForm):
    """Header of a draft quote."""

    class Meta:
        model = Quote
        fields: ClassVar = [
            "contact",
            "title",
            "issue_date",
            "valid_until",
            "reference",
            "intro",
            "terms",
        ]
        widgets: ClassVar = {
            "issue_date": DateInput(),
            "valid_until": DateInput(),
            "intro": forms.Textarea(attrs={"rows": 3}),
            "terms": forms.Textarea(attrs={"rows": 4}),
        }
        labels: ClassVar = {"contact": "Customer"}
        help_texts: ClassVar = {
            "title": "What the quote is for, e.g. Website redesign.",
            "valid_until": "Last day the customer can accept.",
            "intro": "Printed above the lines.",
            "terms": "Printed under the lines, e.g. planning and payment.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            Q(is_customer=True, is_active=True) | Q(pk=self.instance.contact_id or 0),
            company=company,
        )


class QuoteLineForm(InvoiceLineForm):
    """One line of a draft quote; works like an invoice line."""

    class Meta(InvoiceLineForm.Meta):
        model = QuoteLine  # type: ignore[assignment]


QuoteLineFormSet = inlineformset_factory(
    Quote, QuoteLine, form=QuoteLineForm, extra=1, can_delete=True, min_num=0
)


class PublicAcceptForm(StyledFormMixin, forms.Form):
    """The client accepts on the web page."""

    version = forms.IntegerField(widget=forms.HiddenInput)
    name = forms.CharField(label="Your name", max_length=200)
    note = forms.CharField(
        label="Remark", max_length=2000, required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    agree = forms.BooleanField(
        label="I agree to this quote and I may sign for the customer named above.",
        error_messages={"required": "Tick the box to accept."},
    )


class PublicDeclineForm(StyledFormMixin, forms.Form):
    """The client declines on the web page."""

    version = forms.IntegerField(widget=forms.HiddenInput)
    name = forms.CharField(label="Your name", max_length=200)
    note = forms.CharField(
        label="Reason", max_length=2000, required=False, widget=forms.Textarea(attrs={"rows": 2})
    )


class ManualDecisionForm(StyledFormMixin, forms.Form):
    """The seller records a decision made by phone or e-mail."""

    name = forms.CharField(label="Who decided", max_length=200)
    note = forms.CharField(label="How", max_length=2000, required=False)
