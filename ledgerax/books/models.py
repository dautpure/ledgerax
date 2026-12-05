"""Ledger models: accounts, VAT periods, journal entries and their lines.

Rules the database enforces, not just the code:

* a journal line is debit **or** credit, never both, never negative;
* the lines of an entry add up to zero (a deferred constraint trigger checks
  this at commit, see migration ``0003_ledger_rules``);
* posted entries and lines cannot be changed or deleted, except by platform
  tasks (demo purge, account deletion). Corrections are reversal entries.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.books.vat import VatCode
from ledgerax.tenancy.models import Company, TenantModel


class LedgerAccount(TenantModel):
    """One account in a company's chart of accounts (grootboekrekening).

    Attributes:
        company: Owner of the chart.
        code: Account number, e.g. ``1300``. Unique per company.
        name: Display name.
        type: Asset, liability, equity, revenue or expense.
        system_key: Role the software relies on (``receivables``, ``bank``,
            ``vat_high``...). Empty for ordinary accounts.
        default_vat_code: VAT code suggested when this account is picked.
        is_active: Inactive accounts can't receive new postings.
    """

    class Type(models.TextChoices):
        """Account types; the first three are balance sheet, the rest profit and loss."""

        ASSET = "asset", "Asset"
        LIABILITY = "liability", "Liability"
        EQUITY = "equity", "Equity"
        REVENUE = "revenue", "Revenue"
        EXPENSE = "expense", "Expense"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="ledger_accounts")
    code = models.CharField(max_length=10)
    name = models.CharField(max_length=120)
    type = models.CharField(max_length=10, choices=Type.choices)
    system_key = models.CharField(max_length=30, blank=True)
    default_vat_code = models.CharField(max_length=4, choices=VatCode.choices, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["company", "code"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "code"], name="ledgeraccount_unique_code"),
            models.UniqueConstraint(
                fields=["company", "system_key"],
                condition=~Q(system_key=""),
                name="ledgeraccount_unique_system_key",
            ),
        ]

    def __str__(self) -> str:
        """Return "code name"."""
        return f"{self.code} {self.name}"

    @property
    def is_debit_normal(self) -> bool:
        """True for asset and expense accounts, whose balance is normally a debit."""
        return self.type in {self.Type.ASSET, self.Type.EXPENSE}

    @property
    def is_balance_sheet(self) -> bool:
        """True for asset, liability and equity accounts."""
        return self.type in {self.Type.ASSET, self.Type.LIABILITY, self.Type.EQUITY}


class VatPeriod(TenantModel):
    """A VAT return period (a quarter) of one company.

    Every posted entry with VAT is linked to the period of its date, which
    links timesheets, invoices and bills to the VAT return they belong to.

    Attributes:
        company: The company filing the return.
        year: Calendar year.
        quarter: 1 to 4.
        status: Open periods accept postings; filed and locked ones don't.
    """

    class Status(models.TextChoices):
        """Lifecycle of a VAT period."""

        OPEN = "open", "Open"
        FILED = "filed", "Filed"
        LOCKED = "locked", "Locked"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="vat_periods")
    year = models.PositiveSmallIntegerField()
    quarter = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)

    class Meta:
        ordering = ["company", "-year", "-quarter"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year", "quarter"], name="vatperiod_unique"),
            models.CheckConstraint(
                condition=Q(quarter__gte=1, quarter__lte=4), name="vatperiod_quarter_1_4"
            ),
        ]

    def __str__(self) -> str:
        """Return e.g. "Q4 2026"."""
        return f"Q{self.quarter} {self.year}"

    @property
    def start(self) -> dt.date:
        """First day of the quarter."""
        return dt.date(self.year, 3 * self.quarter - 2, 1)

    @property
    def end(self) -> dt.date:
        """Last day of the quarter."""
        if self.quarter == 4:
            return dt.date(self.year, 12, 31)
        return dt.date(self.year, 3 * self.quarter + 1, 1) - dt.timedelta(days=1)

    @property
    def due_date(self) -> dt.date:
        """Filing and payment deadline: the last day of the month after the quarter."""
        nxt = self.end + dt.timedelta(days=1)  # 1 Jan, Apr, Jul or Oct
        return dt.date(nxt.year, nxt.month + 1, 1) - dt.timedelta(days=1)

    @property
    def is_open(self) -> bool:
        """True if postings may still be added."""
        return self.status == self.Status.OPEN


class JournalEntry(TenantModel):
    """A balanced posting (journaalpost). Immutable once saved.

    Attributes:
        company: Whose books.
        number: Sequential per company and year, e.g. ``JE2026-0007``.
        date: Booking date; decides the VAT period.
        description: What happened.
        source: Which module created it.
        reference: Document number it came from, e.g. an invoice number.
        vat_period: VAT quarter of ``date``.
        reversal_of: The entry this one cancels, for corrections.
        created_by: Who posted it.
        created_at: When it was posted.
    """

    class Source(models.TextChoices):
        """Module that created the entry."""

        MANUAL = "manual", "Manual journal"
        INVOICE = "invoice", "Sales invoice"
        CREDIT_NOTE = "credit_note", "Credit note"
        BILL = "bill", "Purchase bill"
        EXPENSE = "expense", "Expense"
        PAYMENT = "payment", "Payment"
        REVERSAL = "reversal", "Reversal"
        OPENING = "opening", "Opening balance"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="journal_entries")
    number = models.CharField(max_length=20)
    date = models.DateField(db_index=True)
    description = models.CharField(max_length=200)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    reference = models.CharField(max_length=40, blank=True)
    vat_period = models.ForeignKey(
        VatPeriod, null=True, blank=True, on_delete=models.RESTRICT, related_name="entries"
    )
    reversal_of = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.RESTRICT, related_name="reversed_by"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name_plural = "journal entries"
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "number"], name="journalentry_unique_number"
            ),
        ]

    def __str__(self) -> str:
        """Return "number description"."""
        return f"{self.number} {self.description}"

    @property
    def total(self) -> Decimal:
        """Sum of the debit side (equal to the credit side)."""
        return sum((line.debit for line in self.lines.all()), Decimal("0.00"))


class JournalLine(TenantModel):
    """One debit or credit on one ledger account.

    Attributes:
        entry: The entry this line belongs to.
        ledger_account: The account posted to.
        debit: Debit amount, or zero.
        credit: Credit amount, or zero.
        description: Optional line text.
        vat_code: VAT code of a turnover, cost or VAT line. The VAT return adds
            up turnover per box from revenue and cost lines and VAT per box
            from VAT lines, using this code.
        contact: Customer or supplier, for receivable and payable lines.
    """

    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines")
    ledger_account = models.ForeignKey(
        LedgerAccount, on_delete=models.RESTRICT, related_name="lines"
    )
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    description = models.CharField(max_length=200, blank=True)
    vat_code = models.CharField(max_length=4, choices=VatCode.choices, blank=True)
    contact = models.ForeignKey(
        "crm.Contact", null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )

    class Meta:
        ordering = ["id"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(debit__gte=0, credit__gte=0), name="journalline_not_negative"
            ),
            models.CheckConstraint(
                condition=(Q(debit=0) & Q(credit__gt=0)) | (Q(credit=0) & Q(debit__gt=0)),
                name="journalline_one_side",
            ),
        ]

    def __str__(self) -> str:
        """Return "account Dr/Cr amount"."""
        side = f"Dr {self.debit}" if self.debit else f"Cr {self.credit}"
        return f"{self.ledger_account} {side}"


class NumberSequence(TenantModel):
    """Gap-free counters for document numbers (Dutch invoices must be sequential).

    Attributes:
        company: Whose numbers.
        key: Series name, e.g. ``invoice-2026``.
        last: Last number handed out.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=40)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "key"], name="numbersequence_unique"),
        ]

    def __str__(self) -> str:
        """Return "key: last"."""
        return f"{self.key}: {self.last}"
