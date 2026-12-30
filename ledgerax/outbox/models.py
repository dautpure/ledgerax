"""E-mails sent to customers."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from ledgerax.quotes.models import Quote
from ledgerax.sales.models import Invoice, InvoiceReminder
from ledgerax.tenancy.models import Company, TenantModel

#: How long a mail may be "sending" before we say that we don't know what happened.
STUCK_AFTER = dt.timedelta(minutes=2)


class SentMail(TenantModel):
    """One e-mail to a customer, about one invoice, credit note or quote.

    Attributes:
        company: The sender.
        kind: What it was for.
        invoice: The invoice or credit note it is about.
        quote: The quote it is about.
        reminder: The reminder it carried, on the invoice's timeline.
        to: The recipient.
        cc: Others who got a copy, comma-separated.
        copy_to: The user's own address when they asked for a copy.
        reply_to: Where the customer's answer goes.
        subject: Subject, as sent.
        body: Text, as sent.
        attachment_name: Name of the attached PDF; empty for none.
        status: How far it got.
        problem: What went wrong, in words for the user.
        dismissed: The user dealt with the problem, so stop warning about it.
        key: Made with the form; sending the same form twice mails once.
        provider_id: The mail service's id.
        sent_by: Who clicked Send.
        created_at: When they did.
        delivered_at: When the customer's mail server took it.
    """

    class Kind(models.TextChoices):
        """What the e-mail is for."""

        INVOICE = "invoice", "Invoice"
        CREDIT_NOTE = "credit_note", "Credit note"
        QUOTE = "quote", "Quote"
        REMINDER = "reminder", "Reminder"

    class Status(models.TextChoices):
        """How far the e-mail got."""

        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        DELIVERED = "delivered", "Delivered"
        FAILED = "failed", "Not delivered"
        SPAM = "spam", "Marked as spam"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="sent_mails")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    invoice = models.ForeignKey(
        Invoice, null=True, blank=True, on_delete=models.CASCADE, related_name="mails"
    )
    quote = models.ForeignKey(
        Quote, null=True, blank=True, on_delete=models.CASCADE, related_name="mails"
    )
    reminder = models.OneToOneField(
        InvoiceReminder, null=True, blank=True, on_delete=models.SET_NULL, related_name="mail"
    )
    to = models.EmailField(max_length=254)
    cc = models.CharField(max_length=1100, blank=True)
    copy_to = models.EmailField(max_length=254, blank=True)
    reply_to = models.EmailField(max_length=254)
    subject = models.CharField(max_length=200)
    body = models.TextField(max_length=5000)
    attachment_name = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SENDING)
    problem = models.CharField(max_length=500, blank=True)
    dismissed = models.BooleanField(default=False)
    key = models.UUIDField(default=uuid.uuid4)
    provider_id = models.CharField(max_length=100, blank=True)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes: ClassVar = [
            models.Index(fields=["account", "created_at"], name="sentmail_account_created")
        ]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["account", "key"], name="sentmail_once_per_form"),
            models.CheckConstraint(
                condition=Q(invoice__isnull=False, quote__isnull=True)
                | Q(invoice__isnull=True, quote__isnull=False),
                name="sentmail_about_one_document",
            ),
        ]

    def __str__(self) -> str:
        """Return e.g. "Reminder to kim@example.com"."""
        return f"{self.get_kind_display()} to {self.to}"

    @property
    def document(self) -> Invoice | Quote:
        """The invoice, credit note or quote it is about."""
        found = self.invoice or self.quote
        assert found is not None  # noqa: S101 - a database constraint says so
        return found

    @property
    def is_stuck(self) -> bool:
        """True when sending was cut off, so nobody knows whether it went out."""
        return self.status == self.Status.SENDING and timezone.now() - self.created_at > STUCK_AFTER

    @property
    def has_problem(self) -> bool:
        """True while the user should do something about it."""
        failed = self.status in {self.Status.FAILED, self.Status.SPAM}
        return (failed or self.is_stuck) and not self.dismissed

    @property
    def status_label(self) -> str:
        """Status for the screen."""
        return "Unknown" if self.is_stuck else self.get_status_display()

    @property
    def badge(self) -> str:
        """Badge class of the status."""
        if self.is_stuck:
            return "badge-warning"
        return {
            self.Status.DELIVERED: "badge-paid",
            self.Status.SENT: "badge-sent",
            self.Status.FAILED: "badge-overdue",
            self.Status.SPAM: "badge-warning",
        }.get(self.Status(self.status), "badge-draft")

    @property
    def explanation(self) -> str:
        """What went wrong, in words for the user."""
        if self.is_stuck:
            return "Sending was interrupted. Ask the customer whether the e-mail arrived."
        return self.problem


#: Statuses that mean the message left Ledgerax.
WENT_OUT = (SentMail.Status.SENT, SentMail.Status.DELIVERED, SentMail.Status.SPAM)
