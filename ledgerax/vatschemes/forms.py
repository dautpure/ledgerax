"""Forms for the KOR and one-stop-shop dates."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django import forms

from ledgerax.books.vat import EU_COUNTRIES, VatCode
from ledgerax.vatschemes.eu_rates import EU_RATES, country_name
from ledgerax.vatschemes.models import VatScheme
from ledgerax.web.forms import DateInput, StyledFormMixin


class KorDatesForm(StyledFormMixin, forms.ModelForm):
    """First and last day under the small business scheme."""

    class Meta:
        model = VatScheme
        fields: ClassVar = ["kor_from", "kor_until"]
        widgets: ClassVar = {"kor_from": DateInput(), "kor_until": DateInput()}
        help_texts: ClassVar = {
            "kor_from": "As confirmed in the letter from the Belastingdienst.",
            "kor_until": "Leave empty while you use the KOR. Over the limit: the day before the "
            "invoice that passed it.",
        }


class OssDatesForm(StyledFormMixin, forms.ModelForm):
    """First and last day in the one-stop shop."""

    class Meta:
        model = VatScheme
        fields: ClassVar = ["oss_from", "oss_until"]
        widgets: ClassVar = {"oss_from": DateInput(), "oss_until": DateInput()}
        help_texts: ClassVar = {
            "oss_from": "First day you charge the VAT of the consumer's country.",
            "oss_until": "Leave empty while you are in the one-stop shop.",
        }


class OssRateForm(StyledFormMixin, forms.Form):
    """Pick a country's VAT rate to use on invoices, for example a reduced one."""

    treatment = forms.ChoiceField(
        label="What you sell",
        choices=[
            (VatCode.SALES_OSS_GOODS.value, "Goods"),
            (VatCode.SALES_OSS_SERVICE.value, "Digital services"),
        ],
    )
    country_rate = forms.ChoiceField(label="Country and rate")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = []
        for code in sorted(EU_COUNTRIES, key=country_name):
            row = EU_RATES.get(code)
            if row is None:
                continue
            options = [
                (f"{code}:{p}", f"{row.name} {p.normalize():f}%{'' if i else ' (standard)'}")
                for i, p in enumerate(row.percentages)
            ]
            choices.append((row.name, options))
        self.fields["country_rate"].choices = choices  # type: ignore[attr-defined]

    def picked(self) -> tuple[str, str, Decimal]:
        """The chosen treatment, country and percentage (after validation).

        Returns:
            ``(treatment, country, percentage)``.
        """
        country, percent = self.cleaned_data["country_rate"].split(":")
        return self.cleaned_data["treatment"], country, Decimal(percent)
