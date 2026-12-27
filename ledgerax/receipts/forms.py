"""Forms for the receipt inbox: upload, review (header and VAT lines), reject.

People type what the receipt shows: the total including VAT, and the VAT rate.
The amount excluding VAT and the VAT follow from those. With several rates
each line gets its own amount including VAT, except one left empty, which is
the rest of the total. The VAT itself is asked only when someone corrects it
(shops round per item), or shown when the receipt was read with another VAT
amount than the calculated one.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django import forms
from django.forms import BaseFormSet, formset_factory

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.tax import default_tax_rate, rates_for
from ledgerax.books.vat import rule
from ledgerax.core.money import ZERO, vat_in_gross
from ledgerax.purchases.forms import cost_accounts
from ledgerax.purchases.models import Expense
from ledgerax.receipts.checks import dec
from ledgerax.receipts.models import Receipt
from ledgerax.web.forms import DateInput, StyledFormMixin


class ReviewForm(StyledFormMixin, forms.ModelForm):
    """The details read from a receipt, as people correct them."""

    class Meta:
        model = Receipt
        fields: ClassVar = [
            "supplier_name",
            "receipt_date",
            "total",
            "number",
            "supplier_vat",
            "supplier_kvk",
            "due_date",
        ]
        widgets: ClassVar = {"receipt_date": DateInput(), "due_date": DateInput()}
        labels: ClassVar = {"total": "Total including VAT", "due_date": "Due date (bills)"}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in ("supplier_name", "receipt_date", "total"):
            self.fields[name].required = True


class LineForm(StyledFormMixin, forms.Form):
    """One VAT line of a receipt.

    ``gross`` may stay empty on one line: that line is the rest of the total.
    ``vat`` is only filled in to replace the calculated VAT.
    """

    description = forms.CharField(max_length=300, required=False)
    gross = forms.DecimalField(label="Incl. VAT", max_digits=18, decimal_places=2, required=False)
    vat = forms.DecimalField(
        label="VAT on the receipt", max_digits=18, decimal_places=2, required=False
    )
    tax_rate = forms.ModelChoiceField(queryset=TaxRate.objects.none(), label="VAT rate")
    account = forms.ModelChoiceField(queryset=LedgerAccount.objects.none(), label="Cost account")

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        # An added line counts even when only its (default) rate is filled in:
        # it then holds the rest of the total.
        kwargs["empty_permitted"] = False
        super().__init__(*args, **kwargs)
        for name, width in (("gross", ""), ("vat", " w-28")):
            self.fields[name].widget.attrs["class"] = f"input text-right tabular-nums{width}"
        rate = self.fields["tax_rate"]
        rate.queryset = rates_for(company, "purchase")  # type: ignore[attr-defined]
        rate.initial = default_tax_rate(company, "P21").pk
        self.fields["account"].queryset = cost_accounts(company)  # type: ignore[attr-defined]
        self.fields["account"].label_from_instance = lambda a: f"{a.code} {a.name}"  # type: ignore[attr-defined]


class BaseLineFormSet(BaseFormSet):
    """The VAT lines of a receipt, completed from its total.

    After validation every kept form has ``gross``, ``net`` and ``vat`` in its
    ``cleaned_data``, and ``rest`` when its amount followed from the total.
    """

    def __init__(self, *args: Any, total: Decimal | None = None, **kwargs: Any) -> None:
        self.total = total
        super().__init__(*args, **kwargs)

    def clean(self) -> None:
        """Work out the empty amount, and the VAT on each line."""
        kept = [
            f for f in self.forms if hasattr(f, "cleaned_data") and not f.cleaned_data.get("DELETE")
        ]
        if self.total is None or any(f.errors for f in kept):
            return
        empty = [f for f in kept if f.cleaned_data.get("gross") is None]
        for form in empty[:-1]:
            form.add_error("gross", "Enter the amount including VAT.")
        if len(empty) > 1:
            return
        if empty:
            given = sum((f.cleaned_data["gross"] for f in kept if f is not empty[0]), ZERO)
            rest = self.total - given
            if len(kept) > 1 and rest * self.total <= 0:
                empty[0].add_error(
                    "gross",
                    "Nothing of the total is left for this line. Correct the other amounts, "
                    "or remove this line.",
                )
                return
            empty[0].cleaned_data |= {"gross": rest, "rest": True}
        for form in kept:
            self._split(form)

    @staticmethod
    def _split(form: Any) -> None:
        """Split a line's amount into net and VAT.

        Args:
            form: A line form with ``gross`` and ``tax_rate`` cleaned.
        """
        data = form.cleaned_data
        gross, rate, printed = data["gross"], data["tax_rate"], data.get("vat")
        calculated = included_vat(gross, rate)
        if printed is None:
            printed = calculated
        elif printed and not has_vat_inside(rate):
            form.add_error(
                "vat", "This VAT rate has no VAT on the receipt. Pick another rate, or clear this."
            )
            return
        elif printed * gross < 0 or abs(printed) >= abs(gross) > 0:
            form.add_error("vat", "The VAT must be part of the amount including VAT.")
            return
        data |= {"vat": printed, "net": gross - printed}


LineFormSet = formset_factory(
    LineForm, formset=BaseLineFormSet, extra=0, min_num=1, validate_min=True, can_delete=True
)


def has_vat_inside(rate: TaxRate) -> bool:
    """Whether a receipt at this rate has VAT in its total.

    Args:
        rate: A purchase tax rate.

    Returns:
        False for 0% and no VAT, and for reverse charge, where the supplier
        charges no VAT and the company declares it itself.
    """
    return bool(rate.rate) and not rule(rate.treatment).reverse_charge


def included_vat(gross: Decimal, rate: TaxRate) -> Decimal:
    """The VAT in an amount as printed on a receipt.

    Args:
        gross: Amount including VAT.
        rate: The line's tax rate.

    Returns:
        The VAT, zero when the rate puts none on the receipt.
    """
    return vat_in_gross(gross, rate.rate) if has_vat_inside(rate) else ZERO


def rate_data(company: Any) -> dict[str, dict[str, Any]]:
    """What the review page needs to split an amount while you type.

    Args:
        company: The company.

    Returns:
        ``{tax rate id: {"rate": percentage as text, "reverse": bool}}``.
    """
    return {
        str(r.pk): {"rate": str(r.rate), "reverse": rule(r.treatment).reverse_charge}
        for r in rates_for(company, "purchase")
    }


class BookForm(StyledFormMixin, forms.Form):
    """How to book a checked receipt."""

    kind = forms.ChoiceField(
        label="Book as",
        choices=[
            (Receipt.BookedAs.EXPENSE, "Expense: already paid"),
            (Receipt.BookedAs.BILL, "Bill: still to pay"),
        ],
    )
    paid_from = forms.ChoiceField(
        label="Paid from", choices=Expense.PaidFrom.choices, required=False
    )
    confirmed = forms.BooleanField(
        label="I checked the highlighted fields against the receipt", required=False
    )


class RejectForm(StyledFormMixin, forms.Form):
    """Why a receipt is taken out of the inbox."""

    REASONS: ClassVar = [
        ("Private purchase", "Private purchase"),
        ("Duplicate", "Duplicate"),
        ("Not a receipt", "Not a receipt"),
        ("Other", "Other"),
    ]
    reason = forms.ChoiceField(choices=REASONS)


def lines_initial(receipt: Receipt) -> list[dict[str, Any]]:
    """Initial values for the line formset from the receipt's stored lines.

    Amounts that were read are kept: a line that doesn't match the total keeps
    its own amount, and VAT that differs from the calculated VAT is filled in
    as a correction.

    Args:
        receipt: The receipt.

    Returns:
        One dict per line.
    """
    lines = receipt.lines or []
    if not lines:
        return [{}]
    rates = TaxRate.objects.filter(company=receipt.company).in_bulk(
        [ln["tax_rate"] for ln in lines if ln.get("tax_rate")]
    )
    adds_up = receipt.total == sum((dec(ln.get("net")) + dec(ln.get("vat")) for ln in lines), ZERO)
    out = []
    for ln in lines:
        vat = dec(ln.get("vat"))
        gross = dec(ln.get("net")) + vat
        rate = rates.get(ln.get("tax_rate"))  # type: ignore[arg-type]
        follows = adds_up and (len(lines) == 1 or ln.get("rest"))
        line = {
            "description": ln.get("description", ""),
            "gross": None if follows else gross,
            "vat": vat if rate and vat != included_vat(gross, rate) else None,
            "account": ln.get("account"),
        }
        if rate:
            line["tax_rate"] = rate.pk
        out.append(line)
    return out


def lines_from(formset: Any) -> list[dict[str, Any]]:
    """Receipt lines (as stored) from a valid line formset.

    Args:
        formset: A bound, valid :data:`LineFormSet`.

    Returns:
        The lines, without deleted ones.
    """
    out = []
    for form in formset.forms:
        data = form.cleaned_data
        if not data or data.get("DELETE"):
            continue
        rate = data["tax_rate"]
        out.append(
            {
                "description": data.get("description", ""),
                # The percentage on the receipt: none when VAT is reverse-charged.
                "vat_rate": f"{rate.rate.normalize():f}" if has_vat_inside(rate) else "0",
                "net": str(data["net"]),
                "vat": str(data["vat"]),
                "tax_rate": rate.pk,
                "account": data["account"].pk,
                "rest": data.get("rest", False),
            }
        )
    return out
