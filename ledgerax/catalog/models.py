"""Products and services (artikelen) with their default price, tax rate and account.

An :class:`Item` saves typing: picking it on an invoice or bill line fills in
the description, price, tax rate and ledger account. Every filled-in value
can still be changed on the line.
"""

from __future__ import annotations

from typing import ClassVar

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.tenancy.models import Company, TenantModel


class Item(TenantModel):
    """A product or service in a company's catalogue.

    Attributes:
        company: Owner of the catalogue.
        name: Short name shown in pickers, unique per company.
        description: Text put on the line; the name is used if empty.
        kind: Service, product or digital service. Sold to consumers in other
            EU countries, the last two can be taxed in the consumer's country.
        unit: Unit the price is for, e.g. "hour" or "piece".
        is_sold: Offered on invoices.
        sales_price: Default price per unit excluding VAT.
        sales_tax_rate: Default VAT rate on invoices.
        revenue_account: Revenue account; empty picks it from the tax rate.
        is_purchased: Offered on bills.
        purchase_price: Default cost per unit excluding VAT.
        purchase_tax_rate: Default VAT rate on bills.
        expense_account: Cost account for bills.
        is_active: Inactive items are hidden from pickers.
    """

    class Kind(models.TextChoices):
        """What the item is."""

        SERVICE = "service", "Service"
        PRODUCT = "product", "Product"
        DIGITAL = "digital", "Digital service (app, download, online course)"

    class Unit(models.TextChoices):
        """Common units; the price is per unit."""

        HOUR = "hour", "Hour"
        DAY = "day", "Day"
        PIECE = "piece", "Piece"
        MONTH = "month", "Month"
        YEAR = "year", "Year"
        KM = "km", "Kilometre"
        FIXED = "fixed", "Fixed price"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="items")
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.SERVICE)
    unit = models.CharField(max_length=10, choices=Unit.choices, default=Unit.HOUR)
    is_sold = models.BooleanField("Sell this", default=True)
    sales_price = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    sales_tax_rate = models.ForeignKey(
        TaxRate, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    revenue_account = models.ForeignKey(
        LedgerAccount, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    is_purchased = models.BooleanField("Buy this", default=False)
    purchase_price = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    purchase_tax_rate = models.ForeignKey(
        TaxRate, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    expense_account = models.ForeignKey(
        LedgerAccount, on_delete=models.RESTRICT, related_name="+", null=True, blank=True
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "name"], name="item_unique_name"),
            models.CheckConstraint(
                condition=Q(is_sold=True) | Q(is_purchased=True), name="item_sold_or_purchased"
            ),
        ]

    def __str__(self) -> str:
        """Return the name."""
        return self.name

    @property
    def line_text(self) -> str:
        """Text put on a document line: the description, or the name."""
        return self.description or self.name

    def clean(self) -> None:
        """Check the item is usable on the documents it is offered on.

        Raises:
            ValidationError: If neither selling nor buying is ticked, or a
                needed tax rate or cost account is missing, or a rate is
                for the wrong side.
        """
        errors: dict[str, str] = {}
        if not self.is_sold and not self.is_purchased:
            errors["is_sold"] = "Tick sell, buy or both."
        if self.is_sold and not self.sales_tax_rate_id:
            errors["sales_tax_rate"] = "Pick the VAT rate for invoices."
        if self.is_purchased:
            if not self.purchase_tax_rate_id:
                errors["purchase_tax_rate"] = "Pick the VAT rate for bills."
            if not self.expense_account_id:
                errors["expense_account"] = "Pick the cost account for bills."
        if self.sales_tax_rate is not None and self.sales_tax_rate.side != "sales":
            errors["sales_tax_rate"] = "Pick a sales rate."
        if self.purchase_tax_rate is not None and self.purchase_tax_rate.side != "purchase":
            errors["purchase_tax_rate"] = "Pick a purchase rate."
        if errors:
            raise ValidationError(errors)

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant from the company.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.account_id = self.company.account_id
        super().save(*args, **kwargs)  # type: ignore[arg-type]
