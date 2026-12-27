"""Bank accounts, imported statement lines and their links to documents.

* A :class:`BankAccount` is one of the company's bank accounts; it books to
  its own ledger account (the default one to ``1100 Bank``).
* A :class:`BankImport` is one uploaded statement file.
* A :class:`BankTransaction` is one line of a statement: money in (positive)
  or out (negative). Uploading the same file twice never duplicates a line.
* A :class:`BankMatch` links (part of) a bank line to what it pays: an
  invoice, a bill, an expense, a VAT quarter, or a ledger account such as
  bank charges. Linking posts the payment to the ledger; removing the link
  reverses that posting.
* A :class:`BankRule` says which ledger account recurring lines (bank fees,
  interest) go to when the user runs auto-match.
"""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry, LedgerAccount, VatPeriod
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company, TenantModel


class BankAccount(TenantModel):
    """A bank account of a company.

    Attributes:
        company: The owner.
        name: Display name, e.g. "ING business account".
        iban: The account number; statements for another IBAN are refused.
        ledger_account: Asset account the bank lines are booked to.
        is_active: Inactive accounts are hidden from the import form.
        created_at: When it was added.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="bank_accounts")
    name = models.CharField(max_length=100)
    iban = models.CharField("IBAN", max_length=34, blank=True)
    ledger_account = models.ForeignKey(
        LedgerAccount, on_delete=models.RESTRICT, related_name="bank_accounts"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "ledger_account"], name="bankaccount_unique_ledger"
            ),
        ]

    def __str__(self) -> str:
        """Return the name with the last four IBAN characters."""
        return f"{self.name} ({self.iban[-4:]})" if self.iban else self.name


class BankImport(TenantModel):
    """One uploaded statement file.

    Attributes:
        company: The company.
        bank_account: Account the lines belong to.
        file_name: Name of the uploaded file.
        rows_total: Lines in the file.
        rows_new: Lines added.
        rows_duplicate: Lines skipped because they were imported before.
        file_format: CSV, CAMT.053 or MT940.
        closing_balance: Balance at the bank after the last line, from the
            file or typed by the user; None when unknown.
        closing_date: Date of that balance.
        created_by: Who uploaded it.
        created_at: When.
    """

    class Format(models.TextChoices):
        """File formats."""

        CSV = "csv", "CSV"
        CAMT = "camt", "CAMT.053"
        MT940 = "mt940", "MT940"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    bank_account = models.ForeignKey(BankAccount, on_delete=models.CASCADE, related_name="imports")
    file_name = models.CharField(max_length=200)
    rows_total = models.PositiveIntegerField(default=0)
    rows_new = models.PositiveIntegerField(default=0)
    rows_duplicate = models.PositiveIntegerField(default=0)
    file_format = models.CharField(
        max_length=5, choices=Format.choices, default=Format.CSV, db_default=Format.CSV
    )
    closing_balance = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    closing_date = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        """Return the file name."""
        return self.file_name


class BankTransaction(TenantModel):
    """One line of a bank statement.

    Attributes:
        company: The company.
        bank_account: The bank account.
        bank_import: The upload it came from.
        date: Booking date.
        amount: Positive for money in, negative for money out.
        counterparty_name: Name of the other party.
        counterparty_iban: Account of the other party.
        description: Payment description (omschrijving / mededelingen).
        reference: Bank or end-to-end reference, if the file has one.
        fingerprint: Identifies the line across uploads (no duplicates).
        status: Unmatched, partly matched or matched; kept up to date by
            :mod:`ledgerax.bank.services`.
        created_at: When imported.
    """

    class Status(models.TextChoices):
        """How much of the line is linked."""

        UNMATCHED = "unmatched", "Unmatched"
        PARTIAL = "partial", "Partly matched"
        MATCHED = "matched", "Matched"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    bank_account = models.ForeignKey(
        BankAccount, on_delete=models.CASCADE, related_name="transactions"
    )
    bank_import = models.ForeignKey(
        BankImport, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions"
    )
    date = models.DateField(db_index=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    counterparty_name = models.CharField(max_length=200, blank=True)
    counterparty_iban = models.CharField(max_length=34, blank=True)
    description = models.CharField(max_length=500, blank=True)
    reference = models.CharField(max_length=100, blank=True)
    fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UNMATCHED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["bank_account", "fingerprint"], name="banktransaction_unique_fingerprint"
            ),
            models.CheckConstraint(condition=~Q(amount=0), name="banktransaction_not_zero"),
        ]

    def __str__(self) -> str:
        """Return "date amount counterparty"."""
        return f"{self.date:%d-%m-%Y} {self.amount} {self.counterparty_name}".strip()

    @property
    def is_incoming(self) -> bool:
        """True for money received."""
        return self.amount > 0

    @property
    def matched_amount(self) -> Decimal:
        """Sum of the linked amounts."""
        return sum((m.amount for m in self.matches.all()), ZERO)

    @property
    def remaining(self) -> Decimal:
        """Part of the amount not linked yet (same sign as ``amount``)."""
        return self.amount - self.matched_amount

    @property
    def text(self) -> str:
        """Counterparty, description and reference in one string, for searching."""
        return " ".join([self.counterparty_name, self.description, self.reference])


class BankMatch(TenantModel):
    """A link between (part of) a bank line and what it pays.

    Exactly one target is set, matching ``kind``. ``amount`` has the sign of
    the bank line's money flow: a customer payment is positive, a supplier
    payment negative, a credit-note refund negative.

    Attributes:
        transaction: The bank line.
        kind: What the line is linked to.
        invoice: Sales invoice or credit note paid.
        bill: Supplier bill paid.
        expense: Expense paid from the bank.
        vat_period: VAT quarter paid to or refunded by the Belastingdienst.
        ledger_account: Account booked to directly (bank fees, interest,
            transfers, tax payments).
        amount: Linked amount, signed like the bank line.
        journal_entry: Posting of the payment (none for an expense already
            booked against this bank account).
        description: Booking text for direct ledger bookings.
        transfer_account: The company's other bank account, when this is a
            transfer between own accounts. Both sides are booked to *Money in
            transit*, so the transfer counts once.
        other_side: The link of the bank line on the other account, once that
            line is there too.
        is_auto: True if found by a Match button rather than linked by hand.
        created_by: Who linked it.
        created_at: When.
    """

    class Kind(models.TextChoices):
        """Target type."""

        INVOICE = "invoice", "Invoice"
        BILL = "bill", "Bill"
        EXPENSE = "expense", "Expense"
        VAT = "vat", "VAT return"
        LEDGER = "ledger", "Ledger account"

    transaction = models.ForeignKey(
        BankTransaction, on_delete=models.CASCADE, related_name="matches"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    invoice = models.ForeignKey(
        "sales.Invoice",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="bank_matches",
    )
    bill = models.ForeignKey(
        "purchases.Bill",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="bank_matches",
    )
    expense = models.ForeignKey(
        "purchases.Expense",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="bank_matches",
    )
    vat_period = models.ForeignKey(
        VatPeriod, null=True, blank=True, on_delete=models.RESTRICT, related_name="bank_matches"
    )
    ledger_account = models.ForeignKey(
        LedgerAccount, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    journal_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    description = models.CharField(max_length=200, blank=True)
    transfer_account = models.ForeignKey(
        BankAccount, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    other_side = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    is_auto = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=~Q(amount=0), name="bankmatch_not_zero"),
            models.CheckConstraint(
                condition=(
                    Q(
                        kind="invoice",
                        invoice__isnull=False,
                        bill__isnull=True,
                        expense__isnull=True,
                        vat_period__isnull=True,
                        ledger_account__isnull=True,
                    )
                    | Q(
                        kind="bill",
                        invoice__isnull=True,
                        bill__isnull=False,
                        expense__isnull=True,
                        vat_period__isnull=True,
                        ledger_account__isnull=True,
                    )
                    | Q(
                        kind="expense",
                        invoice__isnull=True,
                        bill__isnull=True,
                        expense__isnull=False,
                        vat_period__isnull=True,
                        ledger_account__isnull=True,
                    )
                    | Q(
                        kind="vat",
                        invoice__isnull=True,
                        bill__isnull=True,
                        expense__isnull=True,
                        vat_period__isnull=False,
                        ledger_account__isnull=True,
                    )
                    | Q(
                        kind="ledger",
                        invoice__isnull=True,
                        bill__isnull=True,
                        expense__isnull=True,
                        vat_period__isnull=True,
                        ledger_account__isnull=False,
                    )
                ),
                name="bankmatch_one_target",
            ),
        ]

    def __str__(self) -> str:
        """Return "amount to target"."""
        return f"{self.amount} to {self.target_label}"

    @property
    def target(self) -> object:
        """The linked document, quarter or account."""
        return self.invoice or self.bill or self.expense or self.vat_period or self.ledger_account

    @property
    def target_label(self) -> str:
        """Readable name of the target."""
        if self.transfer_account is not None:
            return f"transfer {'to' if self.amount < 0 else 'from'} {self.transfer_account}"
        if self.kind == self.Kind.VAT:
            return f"VAT return {self.vat_period}"
        if self.kind == self.Kind.BILL and self.bill is not None:
            return f"Bill {self.bill.supplier_reference} {self.bill.contact.name}"
        if self.kind == self.Kind.EXPENSE and self.expense is not None:
            return f"Expense {self.expense.merchant}"
        return str(self.target)


class BankRule(TenantModel):
    """Book recurring bank lines to a fixed ledger account when auto-match runs.

    Attributes:
        company: The company.
        name: What the rule is for, e.g. "ING fees".
        match_text: Text that must appear in the counterparty, description or
            reference (not case-sensitive).
        direction: Only money in, only money out, or both.
        ledger_account: Account to book matching lines to.
        is_active: Inactive rules are skipped.
        created_at: When created.
    """

    class Direction(models.TextChoices):
        """Which bank lines the rule applies to."""

        ANY = "any", "Money in and out"
        IN = "in", "Money in"
        OUT = "out", "Money out"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="bank_rules")
    name = models.CharField(max_length=100)
    match_text = models.CharField("Text contains", max_length=100)
    direction = models.CharField(max_length=3, choices=Direction.choices, default=Direction.OUT)
    ledger_account = models.ForeignKey(LedgerAccount, on_delete=models.RESTRICT, related_name="+")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "id"]

    def __str__(self) -> str:
        """Return the name."""
        return self.name

    def applies_to(self, tx: BankTransaction) -> bool:
        """Tell whether a bank line matches this rule.

        Args:
            tx: The bank line.

        Returns:
            True if the text matches and the direction fits.
        """
        if not self.is_active or not self.match_text.strip():
            return False
        if self.direction == self.Direction.IN and tx.amount < 0:
            return False
        if self.direction == self.Direction.OUT and tx.amount > 0:
            return False
        return self.match_text.strip().lower() in tx.text.lower()
