"""Forms for bank accounts, statement upload, manual links and bank rules."""

from __future__ import annotations

from typing import Any, ClassVar

from django import forms

from ledgerax.bank.csv_import import looks_like_iban, normalise_iban
from ledgerax.bank.models import BankAccount, BankImport, BankRule
from ledgerax.bank.statement_files import EXTENSIONS
from ledgerax.books.models import LedgerAccount
from ledgerax.web.forms import DateInput, StyledFormMixin

#: Largest statement file accepted (5 MB is years of lines).
MAX_UPLOAD = 5 * 1024 * 1024


def _postable_accounts(company: Any) -> Any:
    """Active ledger accounts of a company, by code.

    Args:
        company: The company.

    Returns:
        A queryset.
    """
    return LedgerAccount.objects.filter(company=company, is_active=True).order_by("code")


class BankAccountForm(StyledFormMixin, forms.ModelForm):
    """Add or edit a bank account."""

    class Meta:
        model = BankAccount
        fields: ClassVar = ["name", "iban", "ledger_account", "is_active"]
        labels: ClassVar = {"ledger_account": "Ledger account"}
        help_texts: ClassVar = {
            "iban": "Statements for another IBAN are refused. "
            "Filled in from the first upload if empty.",
            "ledger_account": "Where this account's money is booked. Use 1100 Bank for the "
            "main account; add an asset account in the chart of accounts for each extra "
            "bank account.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["ledger_account"].queryset = _postable_accounts(company).filter(  # type: ignore[attr-defined]
            type=LedgerAccount.Type.ASSET
        )

    def clean_iban(self) -> str:
        """Normalise and check the IBAN.

        Returns:
            The compact IBAN, or empty.

        Raises:
            ValidationError: If it doesn't look like an IBAN.
        """
        iban = normalise_iban(self.cleaned_data.get("iban", ""))
        if iban and not looks_like_iban(iban):
            raise forms.ValidationError("This doesn't look like an IBAN.")
        return iban

    def clean_ledger_account(self) -> LedgerAccount:
        """Check no other bank account of the company uses the ledger account.

        Returns:
            The account.

        Raises:
            ValidationError: If it is taken.
        """
        account = self.cleaned_data["ledger_account"]
        taken = BankAccount.objects.filter(company=self.company, ledger_account=account)
        if self.instance.pk:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise forms.ValidationError(
                "Another bank account already books to this ledger account."
            )
        return account


class UploadForm(StyledFormMixin, forms.Form):
    """Upload a bank statement."""

    bank_account = forms.ModelChoiceField(queryset=BankAccount.objects.none(), empty_label=None)
    file = forms.FileField(
        label="Statement file",
        help_text="CAMT.053, MT940 or CSV from your bank, or the Ledgerax template.",
    )

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["bank_account"].queryset = BankAccount.objects.filter(  # type: ignore[attr-defined]
            company=company, is_active=True
        )
        self.fields["file"].widget.attrs["accept"] = ",".join(EXTENSIONS)

    def clean_file(self) -> Any:
        """Refuse very large files.

        Returns:
            The upload.

        Raises:
            ValidationError: If it is over 5 MB.
        """
        f = self.cleaned_data["file"]
        if f.size > MAX_UPLOAD:
            raise forms.ValidationError("The file is larger than 5 MB.")
        return f


class ClosingBalanceForm(StyledFormMixin, forms.ModelForm):
    """The bank's balance at the end of an uploaded statement."""

    class Meta:
        model = BankImport
        fields: ClassVar = ["closing_balance", "closing_date"]
        labels: ClassVar = {"closing_balance": "Closing balance", "closing_date": "On date"}
        help_texts: ClassVar = {
            "closing_balance": "As shown in your online banking; use a minus when overdrawn.",
            "closing_date": "The balance at the end of this day.",
        }
        widgets: ClassVar = {"closing_date": DateInput()}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = True


class LedgerLinkForm(StyledFormMixin, forms.Form):
    """Book (part of) a bank line straight to a ledger account, optionally as a rule."""

    ledger_account = forms.ModelChoiceField(
        queryset=LedgerAccount.objects.none(),
        label="Book to account",
        help_text="Pick another of your bank accounts to book a transfer; it is counted once.",
    )
    amount = forms.DecimalField(
        max_digits=18,
        decimal_places=2,
        required=False,
        help_text="Leave empty to book what is left of the bank line.",
    )
    description = forms.CharField(max_length=200, required=False)
    make_rule = forms.BooleanField(
        required=False,
        label="Create an auto-match rule for this counterparty",
        help_text="Similar lines go to the same account when you run auto-match.",
    )

    def __init__(
        self, *args: Any, company: Any, exclude_pk: int | None = None, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        qs = _postable_accounts(company)
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        self.fields["ledger_account"].queryset = qs  # type: ignore[attr-defined]


class BankRuleForm(StyledFormMixin, forms.ModelForm):
    """Add or edit a bank rule."""

    class Meta:
        model = BankRule
        fields: ClassVar = ["name", "match_text", "direction", "ledger_account", "is_active"]
        labels: ClassVar = {"ledger_account": "Book to account"}
        help_texts: ClassVar = {
            "match_text": "Matched against the counterparty, description and reference, "
            "ignoring upper and lower case. Example: “Kosten zakelijk betalingsverkeer”.",
            "is_active": "Rules are only used when you run auto-match.",
        }

    def __init__(self, *args: Any, company: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["ledger_account"].queryset = _postable_accounts(company)  # type: ignore[attr-defined]
