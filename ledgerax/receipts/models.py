"""The receipt inbox: files waiting to be read, checked and booked.

A :class:`Receipt` is one uploaded file (a photo, a PDF or an e-invoice) with
what was read from it. People check what was read on the review screen and
press *Book*, which turns it into one or more expenses (paid at once) or a
bill (paid later). The file itself is kept as an attachment of the receipt
and is copied onto everything booked from it.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, ClassVar

from django.conf import settings
from django.db import models
from django.db.models import QuerySet

from ledgerax.crm.models import Contact
from ledgerax.tenancy.models import Company, TenantModel


class Receipt(TenantModel):
    """One file in a company's receipt inbox.

    Attributes:
        company: The company the receipt belongs to.
        status: Reading, to review, booked or rejected.
        source: Phone camera, upload or e-mail.
        file_name: Name of the uploaded file, for the list.
        sha256: Hash of the file, to spot the same file twice.
        uploaded_by: Who added it.
        created_at: When it arrived.
        read_at: When reading finished.
        read_method: E-invoice (exact), AI, or not read (typed in by hand).
        read_note: Why a receipt was not read, e.g. "AI reading is off".
        counts_as_scan: The AI read it, so it counts against the plan's
            monthly scans. E-invoices and unread files never count.
        confidence: How sure the reader was per field, 0 to 1, e.g.
            ``{"total": 0.98, "date": 0.7}``.
        supplier_name: Shop or supplier, as read or corrected.
        supplier_vat: Supplier's VAT number.
        supplier_kvk: Supplier's KvK number.
        supplier_iban: Supplier's IBAN (on bills).
        number: Receipt or invoice number.
        receipt_date: Date on the receipt; decides the VAT period.
        due_date: Payment deadline on an invoice.
        total: Amount paid or to pay, including VAT.
        currency: Currency on the receipt (only EUR can be booked).
        card_last4: Last four digits of the card it was paid with, if shown.
        lines: VAT lines as read or corrected: a list of
            ``{"description", "vat_rate", "net", "vat", "account", "tax_rate"}``
            with amounts as strings.
        contact: Supplier it was matched to, if known.
        duplicate_ok: Someone confirmed it is not a duplicate.
        booked_as: Expense or bill, once booked.
        bill: The bill booked from it.
        booked_at: When it was booked.
        booked_by: Who booked it.
        reject_reason: Why it was rejected (private, not a receipt, ...).
        rejected_at: When it was rejected.
    """

    class Status(models.TextChoices):
        """Where the receipt is in the inbox."""

        READING = "reading", "Reading"
        TO_REVIEW = "to_review", "To review"
        BOOKED = "booked", "Booked"
        REJECTED = "rejected", "Rejected"

    class Source(models.TextChoices):
        """How the receipt arrived."""

        CAMERA = "camera", "Phone camera"
        UPLOAD = "upload", "Upload"
        EMAIL = "email", "E-mail"

    class ReadMethod(models.TextChoices):
        """How the details were read."""

        NONE = "none", "Not read"
        EINVOICE = "einvoice", "E-invoice"
        AI = "ai", "AI"

    class BookedAs(models.TextChoices):
        """What a receipt became."""

        EXPENSE = "expense", "Expense"
        BILL = "bill", "Bill"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="receipts")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.READING)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.UPLOAD)
    file_name = models.CharField(max_length=255, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    read_method = models.CharField(
        max_length=10, choices=ReadMethod.choices, default=ReadMethod.NONE
    )
    read_note = models.CharField(max_length=300, blank=True)
    counts_as_scan = models.BooleanField(default=False)
    confidence = models.JSONField(default=dict, blank=True)
    supplier_name = models.CharField("Supplier or shop", max_length=200, blank=True)
    supplier_vat = models.CharField("Supplier VAT number", max_length=20, blank=True)
    supplier_kvk = models.CharField("Supplier KvK number", max_length=8, blank=True)
    supplier_iban = models.CharField("Supplier IBAN", max_length=34, blank=True)
    number = models.CharField("Receipt or invoice number", max_length=60, blank=True)
    receipt_date = models.DateField("Date", null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    total = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="EUR")
    card_last4 = models.CharField(max_length=4, blank=True)
    lines = models.JSONField(default=list, blank=True)
    contact = models.ForeignKey(
        Contact, null=True, blank=True, on_delete=models.RESTRICT, related_name="receipts"
    )
    duplicate_ok = models.BooleanField(default=False)
    booked_as = models.CharField(max_length=10, choices=BookedAs.choices, blank=True)
    bill = models.ForeignKey(
        "purchases.Bill", null=True, blank=True, on_delete=models.RESTRICT, related_name="receipts"
    )
    booked_at = models.DateTimeField(null=True, blank=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reject_reason = models.CharField(max_length=200, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes: ClassVar = [
            models.Index(fields=["company", "status"], name="receipt_company_status"),
            models.Index(fields=["account", "counts_as_scan", "read_at"], name="receipt_scans"),
        ]

    def __str__(self) -> str:
        """Return the supplier and date, or the file name while unread."""
        if self.supplier_name:
            day = f" {self.receipt_date:%d-%m-%Y}" if self.receipt_date else ""
            return f"{self.supplier_name}{day}"
        return self.file_name or f"Receipt {self.pk}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill in the account from the company.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if not self.account_id and self.company_id:
            self.account_id = self.company.account_id
        super().save(*args, **kwargs)

    @property
    def is_open(self) -> bool:
        """True while the receipt can still be changed and booked."""
        return self.status in (self.Status.READING, self.Status.TO_REVIEW)

    @property
    def vat_total(self) -> Decimal:
        """Sum of the VAT on the lines."""
        total = Decimal("0.00")
        for line in self.lines or []:
            try:
                total += Decimal(str(line.get("vat") or "0"))
            except ArithmeticError:
                continue
        return total

    @property
    def bank_matches(self) -> QuerySet[Any]:
        """Bank links of the expenses booked from this receipt.

        Returns:
            A queryset of :class:`~ledgerax.bank.models.BankMatch`.
        """
        from ledgerax.bank.models import BankMatch

        return BankMatch.objects.filter(expense__receipt=self)
