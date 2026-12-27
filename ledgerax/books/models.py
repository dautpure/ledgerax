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
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from ledgerax.books.vat import RULES, VatCode, VatRule, requires_zero_rate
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


class TaxRate(TenantModel):
    """A VAT rate a company can put on invoice, bill and expense lines.

    Every company starts with the Dutch rates (21%, 9%, 0%, reverse charge,
    EU and export). The user can rename them, change the percentage, switch
    them off, or add new ones. The *treatment* ties a rate to the VAT return:
    it decides the return box, whether VAT is reverse-charged and which
    ledger accounts are used, so a custom rate still lands in the right place.

    Documents copy the percentage onto each line when they are finalised, so
    changing a rate later never changes an issued invoice.

    Attributes:
        company: Owner of the rate.
        name: Label shown in pickers and on invoices, e.g. "21% high rate".
        treatment: The :class:`~ledgerax.books.vat.VatCode` this rate follows.
        rate: Percentage applied to the net amount.
        invoice_note: Text printed on the invoice when the rate is used
            (mandatory for reverse charge and exempt supplies).
        is_system: One of the starting rates; it can be edited and switched
            off, but not deleted.
        is_active: Inactive rates are hidden from pickers.
        position: Sort order in pickers.
        country: EU country whose VAT it is, for one-stop-shop (OSS) rates only.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="tax_rates")
    name = models.CharField(max_length=80)
    treatment = models.CharField(max_length=4, choices=VatCode.choices)
    rate = models.DecimalField(max_digits=5, decimal_places=2)
    invoice_note = models.CharField(max_length=200, blank=True)
    is_system = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)
    country = models.CharField(max_length=2, blank=True, default="", db_default="")

    class Meta:
        ordering = ["position", "id"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "name"], name="taxrate_unique_name"),
            models.UniqueConstraint(
                fields=["company", "treatment"],
                condition=Q(is_system=True),
                name="taxrate_one_system_rate_per_treatment",
            ),
            models.CheckConstraint(
                condition=Q(rate__gte=0) & Q(rate__lte=100), name="taxrate_rate_0_to_100"
            ),
        ]

    def __str__(self) -> str:
        """Return the name."""
        return self.name

    @property
    def rule(self) -> VatRule:
        """The VAT rule of the treatment (side, box, reverse charge)."""
        return RULES[self.treatment]

    @property
    def side(self) -> str:
        """``"sales"`` or ``"purchase"``."""
        return self.rule.side

    @property
    def reverse_charge(self) -> bool:
        """True when the buyer accounts for the VAT."""
        return self.rule.reverse_charge

    @property
    def box(self) -> str:
        """VAT return box (rubriek) the rate feeds."""
        return self.rule.box

    def clean(self) -> None:
        """Check the percentage fits the treatment.

        Raises:
            ValidationError: If a zero-rated, exempt or reverse-charged sale
                has a rate above 0%, or a taxed treatment has 0%.
        """
        if self.rate is None or not self.treatment:
            return
        if requires_zero_rate(self.treatment) and self.rate != 0:
            raise ValidationError({"rate": "This treatment carries no VAT; use 0%."})
        if not requires_zero_rate(self.treatment) and self.rate <= 0:
            raise ValidationError({"rate": "This treatment needs a rate above 0%."})

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant from the company and place new rates next to their treatment.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.account_id = self.company.account_id
        if not self.position:
            order = list(VatCode.values).index(self.treatment)
            self.position = (order + 1) * 10 + (0 if self.is_system else 5)
        super().save(*args, **kwargs)  # type: ignore[arg-type]


class VatPeriod(TenantModel):
    """A VAT return period (a quarter) of one company.

    Every posted entry with VAT is linked to the period of its date, which
    links timesheets, invoices and bills to the VAT return they belong to.

    The lifecycle is *open* (VAT postings land here), *locked* (the return
    was finalised: figures frozen, VAT moved to the settlement account, later
    VAT postings go to the next open quarter) and *filed* (the user submitted
    the return to the Belastingdienst).

    Attributes:
        company: The company filing the return.
        year: Calendar year.
        quarter: 1 to 4.
        status: Open, locked (finalised) or filed.
        figures: Snapshot of the finalised return: the boxes in whole euros as
            filed, ``{"boxes": [...], "payable": "123"}``.
        payable: VAT to pay (negative = refund) in whole euros, as finalised.
        settlement_entry: Posting that moved the quarter's VAT balances to the
            VAT settlement account.
        finalised_at: When the return was finalised.
        finalised_by: Who finalised it.
        filed_at: When the user marked it as submitted.
        filed_by: Who marked it as submitted.
        filing_reference: Optional reference from the Belastingdienst receipt.
    """

    class Status(models.TextChoices):
        """Lifecycle of a VAT period."""

        OPEN = "open", "Open"
        FILED = "filed", "Filed"
        LOCKED = "locked", "Finalised"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="vat_periods")
    year = models.PositiveSmallIntegerField()
    quarter = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    figures = models.JSONField(null=True, blank=True, default=dict)
    payable = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    settlement_entry = models.OneToOneField(
        "JournalEntry", null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    finalised_at = models.DateTimeField(null=True, blank=True)
    finalised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    filed_at = models.DateTimeField(null=True, blank=True)
    filed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    filing_reference = models.CharField(max_length=60, blank=True, db_default="")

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
        """True while VAT postings are still reported in this quarter."""
        return self.status == self.Status.OPEN

    @property
    def is_final(self) -> bool:
        """True once the return was finalised (locked or filed)."""
        return self.status != self.Status.OPEN

    @property
    def has_ended(self) -> bool:
        """True once the last day of the quarter is over."""
        return self.end < dt.date.today()


class VatUnity(TenantModel):
    """A fiscal unity for VAT (btw-eenheid): companies that file one combined return.

    Each member keeps its own books and VAT quarters; the combined return
    adds them up. The representative company files and pays.

    Attributes:
        name: Name of the unity, e.g. "Dautpure Holding B.V. c.s.".
        vat_number: The unity's own VAT number from the Belastingdienst.
        representative: Member that files the return and pays the VAT.
        created_at: When the unity was set up.
    """

    name = models.CharField(max_length=200)
    vat_number = models.CharField("VAT number", max_length=14, blank=True)
    representative = models.ForeignKey(
        Company, on_delete=models.RESTRICT, related_name="represented_vat_unities"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "VAT unities"

    def __str__(self) -> str:
        """Return the name."""
        return self.name


class VatUnityMember(TenantModel):
    """Membership of a company in a :class:`VatUnity`. A company joins at most one.

    Attributes:
        unity: The fiscal unity.
        company: The member company.
    """

    unity = models.ForeignKey(VatUnity, on_delete=models.CASCADE, related_name="members")
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="vat_unity_link")

    class Meta:
        ordering = ["company__name"]

    def __str__(self) -> str:
        """Return "company in unity"."""
        return f"{self.company} in {self.unity}"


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
        BANK = "bank", "Bank transaction"
        VAT = "vat", "VAT return"
        REVERSAL = "reversal", "Reversal"
        OPENING = "opening", "Opening balance"
        CLOSING = "closing", "Year-end closing"
        TAX = "tax", "Corporate income tax"
        DIVIDEND = "dividend", "Dividend"
        PAYROLL = "payroll", "Payroll"
        DEPRECIATION = "depreciation", "Depreciation"
        OWNER = "owner", "Private account"
        CONVERSION = "conversion", "Move into a BV"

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


class FiscalYear(TenantModel):
    """A company's financial year (boekjaar) and its year-end status.

    A year is *open* while postings may be dated in it. Closing it books the
    year's profit or loss into other reserves (the closing entry) and locks
    it: :func:`ledgerax.books.posting.post_entry` and a database trigger
    refuse any entry dated in a closed year. The annual accounts are
    *adopted* (vastgesteld) by the shareholders and then *filed* with the
    KvK; once adopted, the year can no longer be reopened.

    Attributes:
        company: Whose books.
        year: The calendar year the financial year starts in.
        start: First day of the year.
        end: Last day of the year.
        status: Open or closed.
        closing_entry: Entry that moved the profit or loss to other reserves.
        closed_at: When the year was closed.
        closed_by: Who closed it.
        adopted_on: Date the shareholders adopted the annual accounts.
        kvk_filed_on: Date the annual accounts were filed with the KvK.
        notes: Free notes, e.g. who the accountant is.
    """

    class Status(models.TextChoices):
        """Lifecycle of a financial year."""

        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="fiscal_years")
    year = models.PositiveSmallIntegerField()
    start = models.DateField()
    end = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    closing_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    adopted_on = models.DateField("Adopted by shareholders on", null=True, blank=True)
    kvk_filed_on = models.DateField("Filed with the KvK on", null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["company", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year"], name="fiscalyear_unique"),
            models.CheckConstraint(condition=Q(end__gt=F("start")), name="fiscalyear_end_after"),
            models.CheckConstraint(
                condition=Q(adopted_on__isnull=True) | Q(status="closed"),
                name="fiscalyear_adopted_only_closed",
            ),
        ]

    def __str__(self) -> str:
        """Return e.g. "FY2026"."""
        return f"FY{self.year}"

    @property
    def is_closed(self) -> bool:
        """True once the year was closed."""
        return self.status == self.Status.CLOSED

    @property
    def has_ended(self) -> bool:
        """True once the last day of the year is over."""
        return self.end < dt.date.today()

    @property
    def keep_records_until(self) -> dt.date:
        """End of the 7-year legal retention period (bewaarplicht) for this year."""
        return dt.date(self.end.year + 7, 12, 31)


class VatCorrection(TenantModel):
    """What to do with VAT found after a quarter's return was filed.

    Postings dated in a final quarter land in the next open return. That is
    right for small corrections; larger ones need a separate supplementary
    return (suppletie) for the old quarter. This row records the choice and
    holds the postings it covers (:class:`VatCorrectionEntry`). While the
    route is *suppletie* those postings are left out of the next return, so
    their VAT is never declared twice.

    Attributes:
        company: Whose books.
        period: The final quarter that is corrected.
        route: Not decided yet, in the next return, or a suppletie.
        found_on: When the error was found; the suppletie is due 8 weeks later.
        status: Open, or filed (suppletie only).
        figures_before: Boxes as declared before, in whole euros, kept on filing.
        figures_after: Boxes as corrected, in whole euros, kept on filing.
        net_vat: Net VAT of the postings in cents, kept on filing.
        payable: Difference to pay (negative = refund) in whole euros.
        settlement_entry: Posting that moved the VAT to the settlement account.
        filed_on: Date the user filed the suppletie.
        filed_by: Who marked it filed.
        reference: Optional reference from the Belastingdienst receipt.
        created_at: When the choice was first recorded.
        created_by: Who recorded it.
    """

    class Route(models.TextChoices):
        """Where the correction is declared."""

        UNDECIDED = "undecided", "Not decided"
        NEXT_RETURN = "next_return", "In the next return"
        SUPPLETIE = "suppletie", "Suppletie"

    class Status(models.TextChoices):
        """Whether the suppletie was filed."""

        OPEN = "open", "Open"
        FILED = "filed", "Filed"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="vat_corrections")
    period = models.ForeignKey(VatPeriod, on_delete=models.RESTRICT, related_name="corrections")
    route = models.CharField(max_length=12, choices=Route.choices, default=Route.UNDECIDED)
    found_on = models.DateField("Error found on")
    status = models.CharField(max_length=6, choices=Status.choices, default=Status.OPEN)
    figures_before = models.JSONField(default=dict, blank=True)
    figures_after = models.JSONField(default=dict, blank=True)
    net_vat = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    payable = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    settlement_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    filed_on = models.DateField(null=True, blank=True)
    filed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reference = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-id"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(status="open") | Q(route="suppletie", filed_on__isnull=False),
                name="vatcorrection_filed_is_suppletie",
            ),
        ]

    def __str__(self) -> str:
        """Return e.g. "Correction Q3 2026"."""
        return f"Correction {self.period}"

    @property
    def is_filed(self) -> bool:
        """True once the suppletie was marked filed."""
        return self.status == self.Status.FILED


class VatCorrectionEntry(TenantModel):
    """A posting covered by a :class:`VatCorrection`. A posting is in at most one.

    Posted entries can't be changed, so the link lives in its own table.

    Attributes:
        correction: The correction.
        entry: The posting with VAT lines.
    """

    correction = models.ForeignKey(VatCorrection, on_delete=models.CASCADE, related_name="links")
    entry = models.OneToOneField(
        JournalEntry, on_delete=models.RESTRICT, related_name="vat_correction_link"
    )

    class Meta:
        verbose_name_plural = "VAT correction entries"

    def __str__(self) -> str:
        """Return "entry in correction"."""
        return f"{self.entry} in {self.correction}"
