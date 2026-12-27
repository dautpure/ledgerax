"""Supplier bills and expenses.

* A :class:`Bill` is a supplier's invoice paid later by bank transfer. It is
  entered as a draft, approved (posted to accounts payable) and then marked
  paid.
* An :class:`Expense` is a receipt that was paid at once, from the company
  bank account, in cash, or privately by the director (to be reimbursed via
  the director's current account). It is posted when saved.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry, LedgerAccount, TaxRate, VatPeriod
from ledgerax.books.tax import TaxedLineMixin
from ledgerax.books.vat import VatCode
from ledgerax.crm.models import Contact
from ledgerax.tenancy.models import Company, TenantModel


class Bill(TenantModel):
    """A purchase invoice from a supplier.

    Attributes:
        company: The buyer.
        contact: The supplier.
        supplier_reference: The supplier's invoice number.
        bill_date: Date on the supplier's invoice; decides the VAT period.
        due_date: Payment deadline.
        status: Draft, open (approved, unpaid) or paid.
        notes: Internal notes.
        subtotal: Total excluding VAT.
        vat_total: VAT shown on the bill (zero when reverse-charged).
        total: Amount to pay the supplier.
        journal_entry: Posting made on approval.
        payment_entry: Posting of the payment.
        paid_on: Date paid.
        vat_period: VAT quarter of the bill date.
        created_at: When entered.
    """

    class Status(models.TextChoices):
        """Lifecycle."""

        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        PAID = "paid", "Paid"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="bills")
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="bills")
    supplier_reference = models.CharField("Supplier invoice number", max_length=60)
    bill_date = models.DateField(default=dt.date.today)
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    vat_total = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    total = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    journal_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    payment_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    paid_on = models.DateField(null=True, blank=True)
    vat_period = models.ForeignKey(
        VatPeriod, null=True, blank=True, on_delete=models.RESTRICT, related_name="bills"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-bill_date", "-id"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "contact", "supplier_reference"],
                name="bill_unique_supplier_reference",
            ),
        ]

    def __str__(self) -> str:
        """Return "supplier reference"."""
        return f"{self.contact} {self.supplier_reference}"

    @property
    def is_draft(self) -> bool:
        """True while the bill can be edited."""
        return self.status == self.Status.DRAFT

    @property
    def is_overdue(self) -> bool:
        """True for an open bill past its due date."""
        return bool(
            self.status == self.Status.OPEN and self.due_date and self.due_date < dt.date.today()
        )

    @property
    def display_status(self) -> str:
        """Status label, with "Overdue" for late open bills."""
        return "Overdue" if self.is_overdue else self.get_status_display()


class BillLine(TaxedLineMixin, TenantModel):
    """One cost line of a bill.

    Attributes:
        bill: The bill.
        position: Sort order.
        description: What was bought.
        expense_account: Cost or asset account to post the net amount to.
        vat_code: Purchase VAT treatment (from the tax rate).
        tax_rate: The company tax rate picked; sets ``vat_code`` and ``vat_rate``.
        vat_rate: VAT percentage copied from the tax rate when saved.
        item: Product or service the line was filled from, if any.
        net_amount: Amount excluding VAT.
        vat_amount: VAT on the line (computed; for reverse charge, the VAT you
            declare and deduct yourself).
    """

    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField(default=0)
    description = models.CharField(max_length=300)
    expense_account = models.ForeignKey(LedgerAccount, on_delete=models.RESTRICT, related_name="+")
    vat_code = models.CharField(
        max_length=4, choices=VatCode.choices, default=VatCode.PURCHASE_HIGH
    )
    tax_rate = models.ForeignKey(
        TaxRate, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    item = models.ForeignKey(
        "catalog.Item", on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    net_amount = models.DecimalField(max_digits=18, decimal_places=2)
    vat_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))

    #: VAT printed on the supplier's invoice. Set it before saving to keep that
    #: amount instead of the calculated one; not stored separately.
    printed_vat: Decimal | None = None

    class Meta:
        ordering = ["position", "id"]

    def __str__(self) -> str:
        """Return the description."""
        return self.description

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant from the bill, the VAT rate from the tax rate, and compute the VAT.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        from ledgerax.books.tax import apply_tax_rate, line_rate
        from ledgerax.books.vat import rule
        from ledgerax.core.money import money, vat_on_net

        self.account_id = self.bill.account_id
        apply_tax_rate(self)
        self.net_amount = money(self.net_amount)
        rate = line_rate(self)
        if self.printed_vat is not None and rate and not rule(self.vat_code).reverse_charge:
            self.vat_amount = money(self.printed_vat)
        else:
            self.vat_amount = vat_on_net(self.net_amount, rate)
        super().save(*args, **kwargs)  # type: ignore[arg-type]


class Expense(TaxedLineMixin, TenantModel):
    """A receipt paid on the spot.

    Attributes:
        company: The company the cost belongs to.
        user: Who entered it.
        date: Date on the receipt; decides the VAT period.
        merchant: Shop or supplier name.
        description: What was bought.
        expense_account: Cost account.
        vat_code: Purchase VAT treatment (from the tax rate).
        tax_rate: The company tax rate picked; sets ``vat_code`` and ``vat_rate``.
        vat_rate: VAT percentage copied from the tax rate when saved.
        gross_amount: Total paid, including VAT.
        vat_amount: VAT included in the gross amount.
        paid_from: Company bank, cash, or privately by the director.
        journal_entry: Posting made when saved.
        reversal_entry: Posting that cancelled it, if voided.
        vat_period: VAT quarter of the date.
        receipt: Receipt inbox item it was booked from, if any. A receipt
            with two VAT rates becomes two expenses.
        created_at: When entered.
    """

    class PaidFrom(models.TextChoices):
        """How the expense was paid; decides the credit side of the posting."""

        BANK = "bank", "Company bank account"
        CASH = "cash", "Cash"
        PRIVATE = "private", "Paid privately (reimburse via current account)"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="expenses")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    date = models.DateField(default=dt.date.today)
    merchant = models.CharField(max_length=200)
    description = models.CharField(max_length=300)
    expense_account = models.ForeignKey(LedgerAccount, on_delete=models.RESTRICT, related_name="+")
    vat_code = models.CharField(
        max_length=4, choices=VatCode.choices, default=VatCode.PURCHASE_HIGH
    )
    tax_rate = models.ForeignKey(
        TaxRate, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2)
    vat_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    paid_from = models.CharField(max_length=10, choices=PaidFrom.choices, default=PaidFrom.BANK)
    journal_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    reversal_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    vat_period = models.ForeignKey(
        VatPeriod, null=True, blank=True, on_delete=models.RESTRICT, related_name="expenses"
    )
    receipt = models.ForeignKey(
        "receipts.Receipt",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="expenses",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=Q(gross_amount__gt=0), name="expense_amount_positive"),
        ]

    def __str__(self) -> str:
        """Return "merchant description"."""
        return f"{self.merchant}: {self.description}"

    @property
    def net_amount(self) -> Decimal:
        """Gross minus VAT."""
        return self.gross_amount - self.vat_amount

    @property
    def is_void(self) -> bool:
        """True once the expense was cancelled by a reversal."""
        return self.reversal_entry_id is not None
