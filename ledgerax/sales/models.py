"""Sales invoices and credit notes.

An :class:`Invoice` starts as a draft that can be edited freely. Finalising
it gives it the next number in its series, posts it to the ledger and links
it to the VAT period of its date; from then on it can't change. Mistakes are
corrected with a credit note, which is an ``Invoice`` of kind
``credit_note`` pointing at the invoice it corrects.

Amounts on credit notes are stored as positive numbers; the kind decides the
direction of the posting and the sign shown on screen.
"""

from __future__ import annotations

import base64
import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.core.validators import MaxValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry, LedgerAccount, TaxRate, VatPeriod
from ledgerax.books.tax import TaxedLineMixin
from ledgerax.books.vat import VatCode
from ledgerax.crm.models import Contact
from ledgerax.tenancy.models import Company, TenantModel


class Invoice(TenantModel):
    """A sales invoice or credit note.

    Attributes:
        company: The seller.
        contact: The customer.
        kind: Invoice or credit note.
        number: Gap-free number per company, year and kind; empty for drafts.
        status: Draft, open (finalised, unpaid), paid or credited.
        issue_date: Invoice date; decides the VAT period.
        due_date: Payment deadline.
        reference: Customer's purchase order or project reference.
        notes: Text printed under the lines.
        language: Language it is printed in. Taken from the customer when
            empty, and kept from then on.
        credited_invoice: For credit notes, the invoice being corrected.
        subtotal: Total excluding VAT.
        vat_total: Total VAT.
        total: Total including VAT.
        journal_entry: Ledger posting made when finalised.
        payment_entry: Ledger posting of the payment.
        paid_on: Date the customer paid.
        vat_period: VAT quarter the invoice is reported in.
        created_at: When the draft was created.
        finalised_at: When it was numbered and posted.
    """

    class Kind(models.TextChoices):
        """Document type."""

        INVOICE = "invoice", "Invoice"
        CREDIT_NOTE = "credit_note", "Credit note"

    class Status(models.TextChoices):
        """Lifecycle."""

        DRAFT = "draft", "Draft"
        OPEN = "open", "Open"
        PAID = "paid", "Paid"
        CREDITED = "credited", "Credited"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="invoices")
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="invoices")
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.INVOICE)
    number = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    issue_date = models.DateField(default=dt.date.today)
    due_date = models.DateField(null=True, blank=True)
    reference = models.CharField("Your reference", max_length=100, blank=True)
    notes = models.TextField(blank=True)
    # Rows from before this field were printed in English, hence the database default.
    language = models.CharField(
        max_length=2, choices=Contact.Language.choices, blank=True, default="", db_default="en"
    )
    credited_invoice = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.RESTRICT, related_name="credit_notes"
    )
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
        VatPeriod, null=True, blank=True, on_delete=models.RESTRICT, related_name="invoices"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    finalised_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "number"],
                condition=~Q(number=""),
                name="invoice_unique_number",
            ),
            models.CheckConstraint(
                condition=Q(status="draft") | ~Q(number=""),
                name="invoice_number_when_final",
            ),
        ]

    def __str__(self) -> str:
        """Return the number, or "Draft" with the customer for drafts."""
        label = "Credit note" if self.is_credit_note else "Invoice"
        return f"{label} {self.number}" if self.number else f"Draft {label.lower()} {self.contact}"

    def save(self, *args: object, **kwargs: object) -> None:
        """Take the language from the customer when none is set.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if not self.language and self.contact_id:
            self.language = self.contact.document_language
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def is_credit_note(self) -> bool:
        """True for credit notes."""
        return self.kind == self.Kind.CREDIT_NOTE

    @property
    def is_draft(self) -> bool:
        """True while the document can still be edited."""
        return self.status == self.Status.DRAFT

    @property
    def sign(self) -> int:
        """+1 for invoices, -1 for credit notes (for display and totals)."""
        return -1 if self.is_credit_note else 1

    @property
    def signed_total(self) -> Decimal:
        """Total with the credit-note sign applied."""
        return self.total * self.sign

    @property
    def is_overdue(self) -> bool:
        """True for an open invoice past its due date."""
        return bool(
            self.status == self.Status.OPEN
            and not self.is_credit_note
            and self.due_date
            and self.due_date < dt.date.today()
        )

    @property
    def display_status(self) -> str:
        """Status label, with "Overdue" for late open invoices."""
        return "Overdue" if self.is_overdue else self.get_status_display()


class InvoiceLine(TaxedLineMixin, TenantModel):
    """One line of an invoice or credit note.

    Attributes:
        invoice: The document.
        position: Sort order.
        description: What was delivered.
        quantity: Number of units or hours.
        unit_price: Price per unit excluding VAT.
        vat_code: Sales VAT treatment (from the tax rate).
        tax_rate: The company tax rate picked; sets ``vat_code`` and ``vat_rate``.
        vat_rate: VAT percentage copied from the tax rate when saved.
        item: Product or service the line was filled from, if any.
        revenue_account: Ledger account the net amount is posted to.
        net_amount: ``quantity * unit_price`` rounded to cents.
    """

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField(default=0)
    description = models.CharField(max_length=300)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("1.00"))
    unit_price = models.DecimalField(max_digits=18, decimal_places=2)
    vat_code = models.CharField(max_length=4, choices=VatCode.choices, default=VatCode.SALES_HIGH)
    tax_rate = models.ForeignKey(
        TaxRate, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    vat_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    item = models.ForeignKey(
        "catalog.Item", on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    revenue_account = models.ForeignKey(
        LedgerAccount, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        ordering = ["position", "id"]

    def __str__(self) -> str:
        """Return the description."""
        return self.description

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant from the invoice, the VAT from the tax rate, and compute the net amount.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        from ledgerax.books.tax import apply_tax_rate
        from ledgerax.core.money import money

        self.account_id = self.invoice.account_id
        apply_tax_rate(self)
        self.net_amount = money(self.quantity * self.unit_price)
        super().save(*args, **kwargs)  # type: ignore[arg-type]


class InvoiceReminder(TenantModel):
    """A payment reminder the user drafted or sent for an overdue invoice.

    The row is the note on the invoice's timeline: what was asked, when and by
    whom. A reminder e-mailed from Ledgerax also has a ``mail``
    (:class:`ledgerax.outbox.models.SentMail`).

    Attributes:
        invoice: The overdue invoice.
        level: First, second or final reminder.
        status: Drafted (text prepared) or sent (from Ledgerax, or the user says they sent it).
        language: Language of the text.
        subject: Subject of the e-mail.
        body: The text as the user left it.
        amount: What was still open on the invoice.
        created_at: When it was recorded.
        created_by: Who recorded it.
    """

    class Level(models.IntegerChoices):
        """How firm the reminder is."""

        FIRST = 1, "Friendly reminder"
        SECOND = 2, "Second reminder"
        FINAL = 3, "Final notice"

    class Status(models.TextChoices):
        """What the user did with it."""

        DRAFTED = "drafted", "Drafted"
        SENT = "sent", "Sent"

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="reminders")
    level = models.PositiveSmallIntegerField(choices=Level.choices)
    status = models.CharField(max_length=8, choices=Status.choices)
    language = models.CharField(max_length=2, choices=Contact.Language.choices)
    subject = models.CharField(max_length=200)
    body = models.TextField(max_length=5000)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        """Return e.g. "Second reminder for Invoice 2026-0001"."""
        return f"{self.get_level_display()} for {self.invoice}"


class InvoiceSettings(TenantModel):
    """How a company's invoices look, and the payment term new customers start with.

    A company without a row uses the defaults (:func:`ledgerax.sales.layout.settings_for`).
    The design applies to every print, also of older invoices; what an invoice
    says (lines, amounts, dates, language) is fixed when it is finalised.

    Attributes:
        company: The seller.
        template: The page design.
        accent: Colour of the headings, lines and bands, as ``#rrggbb``.
        logo: The logo as a PNG file, resized on upload; empty for none. Kept in
            the database because it is small and row-level security covers it.
        footer_nl: Closing text on Dutch documents.
        footer_en: Closing text on English documents.
        default_payment_days: Payment term filled in for a new customer.
    """

    class Template(models.TextChoices):
        """Page designs."""

        CLASSIC = "classic", "Classic"
        MODERN = "modern", "Modern"
        COMPACT = "compact", "Compact"

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name="invoice_settings"
    )
    template = models.CharField(max_length=10, choices=Template.choices, default=Template.CLASSIC)
    accent = models.CharField(
        "Colour",
        max_length=7,
        default="#111827",
        validators=[RegexValidator(r"\A#[0-9a-fA-F]{6}\Z", "Use a colour such as #3d4df5.")],
    )
    logo = models.BinaryField(blank=True, default=bytes)
    footer_nl = models.TextField("Closing text, Dutch", max_length=500, blank=True)
    footer_en = models.TextField("Closing text, English", max_length=500, blank=True)
    default_payment_days = models.PositiveSmallIntegerField(
        "Payment term for new customers (days)", default=30, validators=[MaxValueValidator(365)]
    )

    class Meta:
        verbose_name_plural = "invoice settings"

    def __str__(self) -> str:
        """Return "Invoice design of company"."""
        return f"Invoice design of {self.company}"

    @property
    def logo_uri(self) -> str:
        """The logo as a ``data:`` address for an ``<img>``, or an empty string."""
        if not self.logo:
            return ""
        return f"data:image/png;base64,{base64.b64encode(bytes(self.logo)).decode()}"

    def _contrast_with_white(self) -> float:
        """Contrast ratio of the accent colour against white (WCAG 2), 1 to 21."""
        parts = [int(self.accent[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
        return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05)

    @property
    def text_on_accent(self) -> str:
        """Text colour that stays readable on a band in the accent colour."""
        return "#ffffff" if self._contrast_with_white() >= 4.5 else "#111827"

    @property
    def accent_text(self) -> str:
        """The accent colour for text on white, or near-black when it is too light to read."""
        return self.accent if self._contrast_with_white() >= 4.5 else "#111827"

    def footer(self, language: str) -> str:
        """The closing text in a language.

        Args:
            language: ``nl`` or ``en``.

        Returns:
            The text; empty when none is set for that language.
        """
        return self.footer_nl if language == "nl" else self.footer_en
