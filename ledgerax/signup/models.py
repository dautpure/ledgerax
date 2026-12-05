"""Sign-ups and requests to join an existing customer account.

A :class:`Signup` is a platform row (no tenant yet, no row-level security):
it keeps what a person typed on the sign-up form until they confirm their
e-mail address. A :class:`JoinRequest` belongs to the customer account the
person asked to join, so it is a tenant row: that account's customer admins
see it, and so does the person who asked.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from ledgerax.tenancy.models import Company, TenantModel


class Signup(models.Model):
    """What a person typed when they signed up themselves.

    Attributes:
        user: The new login; inactive until the e-mail address is confirmed.
        kvk_number: The KvK number they typed (8 digits).
        company_name: Company name, needed when the KvK number is new.
        legal_form: Legal form of that new company.
        status: Where the sign-up stands.
        created_at: When the form was sent.
        confirmed_at: When the e-mail address was confirmed.
    """

    class Status(models.TextChoices):
        """Stages of a sign-up."""

        PENDING_EMAIL = "pending_email", "Waiting for e-mail confirmation"
        NEW_ACCOUNT = "new_account", "Started a new customer account"
        JOIN_REQUESTED = "join_requested", "Asked to join an existing customer"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="signup"
    )
    kvk_number = models.CharField("KvK number", max_length=8)
    company_name = models.CharField(max_length=200, blank=True)
    legal_form = models.CharField(
        max_length=20, choices=Company.LegalForm.choices, default=Company.LegalForm.BV
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_EMAIL)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "sign-up"

    def __str__(self) -> str:
        """Return the e-mail address and KvK number."""
        return f"{self.user} (KvK {self.kvk_number})"


class JoinRequest(TenantModel):
    """A person's request to join a customer account that already uses Ledgerax.

    Attributes:
        user: The person asking.
        company: The company whose KvK number they typed.
        status: Pending, approved or rejected.
        created_at: When the request was made.
        decided_at: When a customer admin decided.
        decided_by: The customer admin who decided.
    """

    class Status(models.TextChoices):
        """Decision on a request."""

        PENDING = "pending", "Waiting for a decision"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="join_requests"
    )
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="join_requests")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["account", "user"],
                condition=models.Q(status="pending"),
                name="joinrequest_one_pending_per_account",
            )
        ]

    def __str__(self) -> str:
        """Return who asked to join which company."""
        return f"{self.user} → {self.company}"
