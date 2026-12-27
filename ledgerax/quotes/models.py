"""Quotes (offertes) and their lines.

A :class:`Quote` starts as a draft. Sending it gives it a number and a
private web link; the client reads the quote there and accepts or declines
it without a login. An accepted quote can't change any more and becomes a
draft invoice in one click. Nothing about a quote touches the ledger.
"""

from __future__ import annotations

import datetime as dt
import secrets
from decimal import Decimal
from typing import ClassVar

from django.db import models
from django.db.models import Q
from django.utils import timezone

from ledgerax.crm.models import Contact
from ledgerax.sales.lines import SalesLine
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company, TenantModel

#: Days a new quote stays open for acceptance.
DEFAULT_VALID_DAYS = 30


def new_token() -> str:
    """Make the secret part of a quote's web link.

    Returns:
        43 random URL-safe characters (256 bits).
    """
    return secrets.token_urlsafe(32)


def default_valid_until() -> dt.date:
    """Last day a quote made today can be accepted.

    Returns:
        The date, :data:`DEFAULT_VALID_DAYS` from now.
    """
    return timezone.localdate() + dt.timedelta(days=DEFAULT_VALID_DAYS)


class Quote(TenantModel):
    """A price offer to a customer.

    Attributes:
        company: The seller.
        contact: The customer.
        number: Number per company and year (``Q2027-0001``); empty until sent.
        title: What the quote is for, printed as its heading.
        status: Draft, sent, accepted or declined. "Expired" and "Invoiced"
            follow from the dates and the invoice (see :attr:`display_status`).
        issue_date: Date on the quote.
        valid_until: Last day the client can accept.
        reference: Customer's reference, copied to the invoice.
        intro: Text above the lines.
        terms: Conditions printed under the lines.
        subtotal: Total excluding VAT.
        vat_total: Total VAT.
        total: Total including VAT.
        token: Secret in the web link.
        version: Goes up each time a sent quote is changed, so nobody accepts
            a text they have not seen.
        sent_at: When the current version was sent.
        opened_at: When the current version's link was first opened by
            someone who was not signed in.
        decided_at: When it was accepted or declined.
        decided_by: Name the client typed, or who told the seller.
        decided_online: True when the client decided on the web page.
        decided_ip: The client's IP address, for an online decision.
        decision_note: The client's remark or reason.
        invoice: The invoice made from the quote.
        created_at: When the draft was created.
    """

    class Status(models.TextChoices):
        """Lifecycle."""

        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="quotes")
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="quotes")
    number = models.CharField(max_length=20, blank=True)
    title = models.CharField("Subject", max_length=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    issue_date = models.DateField("Quote date", default=timezone.localdate)
    valid_until = models.DateField(default=default_valid_until)
    reference = models.CharField("Customer's reference", max_length=100, blank=True)
    intro = models.TextField("Introduction", blank=True)
    terms = models.TextField("Terms", blank=True)
    subtotal = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    vat_total = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    total = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0.00"))
    token = models.CharField(max_length=64, unique=True, default=new_token, editable=False)
    version = models.PositiveSmallIntegerField(default=1)
    sent_at = models.DateTimeField(null=True, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.CharField(max_length=200, blank=True)
    decided_online = models.BooleanField(default=False)
    decided_ip = models.GenericIPAddressField(null=True, blank=True)
    decision_note = models.TextField(blank=True)
    invoice = models.OneToOneField(
        Invoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="quote"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "number"], condition=~Q(number=""), name="quote_unique_number"
            ),
            models.CheckConstraint(
                condition=Q(status="draft") | ~Q(number=""), name="quote_number_when_sent"
            ),
            models.CheckConstraint(
                condition=Q(valid_until__gte=models.F("issue_date")),
                name="quote_valid_until_after_date",
                violation_error_message="The quote can't expire before its own date.",
            ),
        ]

    def __str__(self) -> str:
        """Return the number, or "Draft quote" with the customer for drafts."""
        return f"Quote {self.number}" if self.number else f"Draft quote {self.contact}"

    @property
    def is_draft(self) -> bool:
        """True while the quote can be edited."""
        return self.status == self.Status.DRAFT

    @property
    def is_expired(self) -> bool:
        """True for a sent quote past its last day."""
        return self.status == self.Status.SENT and self.valid_until < timezone.localdate()

    @property
    def is_open(self) -> bool:
        """True while the client can still accept."""
        return self.status == self.Status.SENT and not self.is_expired

    @property
    def display_status(self) -> str:
        """Status label, with "Expired" and "Invoiced" where they apply."""
        if self.invoice_id:
            return "Invoiced"
        return "Expired" if self.is_expired else self.get_status_display()

    @property
    def link_key(self) -> str:
        """The last part of the web link: account id and secret.

        The account id only tells the database whose rows to look in; the
        secret is what gives access.
        """
        return f"{self.account_id}-{self.token}"


class QuoteLine(SalesLine):
    """One line of a quote.

    Attributes:
        quote: The quote.
    """

    parent_field = "quote"

    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="lines")
