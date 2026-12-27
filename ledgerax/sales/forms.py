"""Forms for invoices, credit notes and their lines."""

from __future__ import annotations

import io
from typing import Any, ClassVar

from django import forms
from django.db.models import Q
from django.forms import inlineformset_factory
from PIL import Image, ImageOps, UnidentifiedImageError

from ledgerax.books.models import LedgerAccount
from ledgerax.books.tax import rates_for
from ledgerax.catalog.models import Item
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice, InvoiceLine, InvoiceSettings
from ledgerax.vatschemes.rates import standard_sales_rate
from ledgerax.web.forms import DateInput, StyledFormMixin


class InvoiceForm(StyledFormMixin, forms.ModelForm):
    """Header of a draft invoice or credit note."""

    class Meta:
        model = Invoice
        fields: ClassVar = ["contact", "issue_date", "due_date", "reference", "language", "notes"]
        widgets: ClassVar = {"issue_date": DateInput(), "due_date": DateInput()}
        labels: ClassVar = {"contact": "Customer", "issue_date": "Invoice date"}
        help_texts: ClassVar = {
            "due_date": "Leave empty to use the customer's payment terms.",
            "notes": "Printed under the lines.",
            "language": "Headings, dates and VAT remarks. Your own texts stay as typed.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            company=company, is_customer=True, is_active=True
        )
        self.fields["language"].choices = [  # type: ignore[attr-defined]
            ("", "Automatic: the customer's language"),
            *Contact.Language.choices,
        ]

    def clean(self) -> dict[str, Any]:
        """Follow a newly picked customer's language unless the user picked one too.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        if "contact" in self.changed_data and "language" not in self.changed_data:
            data["language"] = ""
        return data


class InvoiceLineForm(StyledFormMixin, forms.ModelForm):
    """One line of a draft invoice.

    Picking an item fills in the description, price, tax rate and revenue
    account (in the browser, and here for any value left empty). New lines
    start at the 21% rate (or the KOR exemption); every value stays editable.
    """

    class Meta:
        model = InvoiceLine
        fields: ClassVar = [
            "item",
            "description",
            "quantity",
            "unit_price",
            "tax_rate",
            "revenue_account",
        ]
        labels: ClassVar = {
            "item": "Item",
            "unit_price": "Price",
            "tax_rate": "VAT",
            "revenue_account": "Revenue account",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        inst = self.instance
        item = self.fields["item"]
        item.queryset = Item.objects.filter(  # type: ignore[attr-defined]
            Q(company=company, is_active=True, is_sold=True) | Q(pk=inst.item_id or 0)
        )
        item.empty_label = "—"  # type: ignore[attr-defined]
        item.required = False
        rate = self.fields["tax_rate"]
        rate.queryset = rates_for(company, "sales", include=[inst.tax_rate_id])  # type: ignore[attr-defined]
        rate.required = True
        rate.empty_label = None  # type: ignore[attr-defined]
        if not inst.pk and "tax_rate" not in self.initial:
            self.initial["tax_rate"] = standard_sales_rate(company).pk
        account = self.fields["revenue_account"]
        account.queryset = LedgerAccount.objects.filter(  # type: ignore[attr-defined]
            company=company, type=LedgerAccount.Type.REVENUE, is_active=True
        )
        account.empty_label = "Automatic (by VAT rate)"  # type: ignore[attr-defined]
        self.fields["description"].required = False
        self.fields["unit_price"].required = False
        self.fields["quantity"].widget.attrs.update({"step": "0.01", "class": "input text-right"})
        self.fields["unit_price"].widget.attrs.update({"step": "0.01", "class": "input text-right"})

    def clean(self) -> dict[str, Any]:
        """Fill empty values from the picked item, then require description and price.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        item: Item | None = data.get("item")
        if item is not None:
            if not data.get("description"):
                data["description"] = item.line_text
            if data.get("unit_price") is None and item.sales_price is not None:
                data["unit_price"] = item.sales_price
            if not data.get("revenue_account") and item.revenue_account_id:
                data["revenue_account"] = item.revenue_account
        if not data.get("description"):
            self.add_error("description", "Enter a description or pick an item.")
        if data.get("unit_price") is None:
            self.add_error("unit_price", "Enter a price.")
        return data


InvoiceLineFormSet = inlineformset_factory(
    Invoice, InvoiceLine, form=InvoiceLineForm, extra=1, can_delete=True, min_num=0
)


class PaymentForm(forms.Form):
    """Date a payment was received or refunded."""

    date = forms.DateField(widget=DateInput(attrs={"class": "input h-8 w-40"}))


#: Largest logo file accepted, in bytes.
MAX_LOGO_BYTES = 5 * 1024 * 1024
#: Most pixels accepted, so a tiny file can't unpack into gigabytes.
MAX_LOGO_PIXELS = 40_000_000
#: Logos are scaled down to fit this box: sharp in print, small in the database.
LOGO_BOX = (1000, 400)


def clean_logo(upload: Any) -> bytes:
    """Turn an uploaded picture into a small PNG.

    Drawing it again also drops anything hidden in the file, such as the
    location of a photo. SVG is refused because it can hold scripts.

    Args:
        upload: The uploaded file.

    Returns:
        PNG data that fits :data:`LOGO_BOX`.

    Raises:
        forms.ValidationError: If it is too large or not a PNG, JPG or WebP picture.
    """
    if upload.size > MAX_LOGO_BYTES:
        raise forms.ValidationError("The logo is larger than 5 MB. Save a smaller version.")
    try:
        with Image.open(upload, formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > MAX_LOGO_PIXELS:
                raise forms.ValidationError("The logo has too many pixels. Save a smaller version.")
            picture = ImageOps.exif_transpose(source).convert("RGBA")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise forms.ValidationError("Use a PNG, JPG or WebP picture for the logo.") from exc
    picture.thumbnail(LOGO_BOX)
    out = io.BytesIO()
    picture.save(out, "PNG", optimize=True)
    return out.getvalue()


class InvoiceSettingsForm(StyledFormMixin, forms.ModelForm):
    """The Invoice design screen."""

    logo_file = forms.FileField(
        label="Logo",
        required=False,
        help_text="PNG, JPG or WebP, up to 5 MB. A PNG with a transparent background looks best.",
        widget=forms.FileInput(
            attrs={
                "accept": "image/png,image/jpeg,image/webp",
                "class": "block w-full text-sm text-neutral-600 file:mr-3 file:rounded-md "
                "file:border-0 file:bg-brand-50 file:px-3 file:py-1.5 file:font-medium "
                "file:text-brand-700",
            }
        ),
    )
    remove_logo = forms.BooleanField(label="Remove the logo", required=False)

    class Meta:
        model = InvoiceSettings
        fields: ClassVar = [
            "template",
            "accent",
            "footer_nl",
            "footer_en",
            "default_payment_days",
        ]
        widgets: ClassVar = {
            "template": forms.RadioSelect,
            "footer_nl": forms.Textarea(attrs={"rows": 3}),
            "footer_en": forms.Textarea(attrs={"rows": 3}),
            "accent": forms.TextInput(attrs={"type": "color", "class": "input w-20 p-1"}),
        }
        help_texts: ClassVar = {
            "footer_nl": "Printed at the bottom, e.g. a thank you or your general terms.",
            "footer_en": "The same for English invoices.",
            "default_payment_days": "Filled in when you add a customer. Existing customers keep "
            "their own term.",
        }

    def clean_logo_file(self) -> bytes | None:
        """Check and shrink the logo.

        Returns:
            PNG data, or None when no file was chosen.
        """
        upload = self.cleaned_data.get("logo_file")
        return clean_logo(upload) if upload else None

    def save(self, commit: bool = True) -> InvoiceSettings:
        """Store the settings with the new logo; a new logo wins over "remove".

        Args:
            commit: Save to the database.

        Returns:
            The settings.
        """
        if self.cleaned_data.get("logo_file"):
            self.instance.logo = self.cleaned_data["logo_file"]
        elif self.cleaned_data.get("remove_logo"):
            self.instance.logo = b""
        return super().save(commit)
