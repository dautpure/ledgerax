"""Customers and suppliers (relaties) of a company, and the people who work there.

A :class:`Contact` is an organisation or person a company does business
with. The same contact can be a customer, a supplier or both. Their country
and VAT number decide the default VAT treatment of invoices and bills.
"""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from ledgerax.books.vat import EU_COUNTRIES, default_purchase_code, default_sales_code
from ledgerax.tenancy.models import Company, TenantModel


class Contact(TenantModel):
    """A customer or supplier.

    Attributes:
        company: The company that does business with this contact.
        name: Registered or personal name.
        is_customer: Shown under Customers and selectable on invoices.
        is_supplier: Shown under Suppliers and selectable on bills.
        kvk_number: Dutch Chamber of Commerce number, if any.
        vat_number: VAT id; required for reverse-charged EU supplies.
        email: Address invoices are sent to.
        phone: Main phone number.
        address_line: Street and number.
        postal_code: Postcode.
        city: City.
        country: ISO country code, ``NL`` by default.
        payment_terms_days: Days until an invoice is due.
        hourly_rate: Default rate for timesheet entries.
        notes: Free text.
        is_active: Archived contacts are hidden from pickers.
        created_at: When the contact was added.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="contacts")
    name = models.CharField(max_length=200)
    is_customer = models.BooleanField(default=True)
    is_supplier = models.BooleanField(default=False)
    kvk_number = models.CharField("KvK number", max_length=8, blank=True)
    vat_number = models.CharField("VAT number", max_length=20, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    address_line = models.CharField("Address", max_length=200, blank=True)
    postal_code = models.CharField(max_length=12, blank=True)
    city = models.CharField(max_length=100, blank=True)
    country = models.CharField(max_length=2, default="NL")
    payment_terms_days = models.PositiveSmallIntegerField("Payment terms (days)", default=30)
    hourly_rate = models.DecimalField(
        "Default hourly rate", max_digits=18, decimal_places=2, null=True, blank=True
    )
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(is_customer=True) | Q(is_supplier=True),
                name="contact_is_customer_or_supplier",
            ),
            models.CheckConstraint(
                condition=Q(hourly_rate__isnull=True) | Q(hourly_rate__gte=0),
                name="contact_rate_not_negative",
            ),
        ]

    def __str__(self) -> str:
        """Return the contact name."""
        return self.name

    def clean(self) -> None:
        """Normalise the country and VAT number and check the roles.

        Raises:
            ValidationError: If the contact is neither customer nor supplier.
        """
        self.country = (self.country or "NL").upper()
        self.vat_number = self.vat_number.replace(" ", "").replace(".", "").upper()
        if not (self.is_customer or self.is_supplier):
            raise ValidationError("Tick customer, supplier or both.")

    @property
    def is_eu_business(self) -> bool:
        """True for a business in another EU country (has a VAT number)."""
        return self.country in EU_COUNTRIES and bool(self.vat_number)

    @property
    def sales_vat_code(self) -> str:
        """Default VAT code for invoices to this contact."""
        return default_sales_code(self.country, bool(self.vat_number))

    @property
    def purchase_vat_code(self) -> str:
        """Default VAT code for bills from this contact."""
        return default_purchase_code(self.country)

    @property
    def address_lines(self) -> list[str]:
        """Postal address as lines for invoices, skipping empty parts."""
        city = " ".join(p for p in (self.postal_code, self.city) if p)
        country = "" if self.country == "NL" else self.country
        return [p for p in (self.address_line, city, country) if p]

    @property
    def default_rate(self) -> Decimal:
        """Hourly rate for new time entries, zero when not set."""
        return self.hourly_rate or Decimal("0.00")


class ContactPerson(TenantModel):
    """A person at a customer or supplier.

    Attributes:
        contact: The organisation.
        name: Full name.
        role: Job title or role, e.g. "Accounts payable".
        email: E-mail address.
        phone: Phone number.
        is_primary: The main person to address invoices to.
    """

    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="people")
    name = models.CharField(max_length=200)
    role = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    is_primary = models.BooleanField(default=False)

    class Meta:
        ordering = ["-is_primary", "name"]
        verbose_name_plural = "contact people"

    def __str__(self) -> str:
        """Return the person's name."""
        return self.name

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant account from the contact so RLS can filter on it.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.account_id = self.contact.account_id
        super().save(*args, **kwargs)  # type: ignore[arg-type]
