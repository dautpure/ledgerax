"""Forms for recurring invoices and their lines."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory
from django.utils import timezone

from ledgerax.crm.models import Contact
from ledgerax.recurring.models import RecurringInvoice, RecurringLine
from ledgerax.sales.forms import InvoiceLineForm
from ledgerax.web.forms import DateInput, StyledFormMixin


class RecurringInvoiceForm(StyledFormMixin, forms.ModelForm):
    """The schedule and header of a recurring invoice."""

    class Meta:
        model = RecurringInvoice
        fields: ClassVar = [
            "contact",
            "name",
            "every_months",
            "next_date",
            "end_date",
            "billed_period",
            "on_due",
            "reference",
            "notes",
        ]
        widgets: ClassVar = {
            "next_date": DateInput(),
            "end_date": DateInput(),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
        labels: ClassVar = {"contact": "Customer"}
        help_texts: ClassVar = {
            "name": "Only you see this, e.g. Monthly retainer.",
            "end_date": "Leave empty to go on until you pause it.",
            "notes": "Printed under the lines. {period} works here too.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            Q(is_customer=True, is_active=True) | Q(pk=self.instance.contact_id or 0),
            company=company,
        )
        # Django compares a date with a "today" default to a hidden copy in the
        # page; compare it with the saved date instead.
        self.fields["next_date"].show_hidden_initial = False

    def clean(self) -> dict[str, Any]:
        """Refuse a new date in the past, or one that was invoiced already.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        date = data.get("next_date")
        if date and "next_date" in self.changed_data:
            if date < timezone.localdate():
                self.add_error("next_date", "Pick today or a later date.")
            elif self.instance.pk and self.instance.runs.filter(scheduled_for=date).exists():
                self.add_error("next_date", "The invoice for this date was already made.")
        end = data.get("end_date")
        if date and end and end < date:
            self.add_error("end_date", "The last day is before the next invoice date.")
        return data

    def save(self, commit: bool = True) -> RecurringInvoice:
        """Aim for the new day of the month when the date was changed.

        Args:
            commit: Save to the database.

        Returns:
            The schedule.
        """
        if "next_date" in self.changed_data or self.instance.day_of_month is None:
            self.instance.day_of_month = self.cleaned_data["next_date"].day
        return super().save(commit)


class RecurringLineForm(InvoiceLineForm):
    """One line of a recurring invoice; works like an invoice line."""

    class Meta(InvoiceLineForm.Meta):
        model = RecurringLine  # type: ignore[assignment]


RecurringLineFormSet = inlineformset_factory(
    RecurringInvoice, RecurringLine, form=RecurringLineForm, extra=1, can_delete=True, min_num=0
)
