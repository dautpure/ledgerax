"""The line fields shared by quotes and recurring invoices.

Both end up as invoice lines, so they carry the same fields as
:class:`~ledgerax.sales.models.InvoiceLine` and :func:`copy_lines` turns one
into the other.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Any

from django.db import models

from ledgerax.books.models import LedgerAccount, TaxRate
from ledgerax.books.tax import TaxedLineMixin, apply_tax_rate
from ledgerax.books.vat import VatCode
from ledgerax.core.money import money
from ledgerax.tenancy.models import TenantModel


class SalesLine(TaxedLineMixin, TenantModel):
    """Abstract line with a quantity, price and tax rate.

    Attributes:
        position: Sort order.
        description: What is delivered.
        quantity: Number of units or hours.
        unit_price: Price per unit excluding VAT.
        vat_code: Sales VAT treatment (from the tax rate).
        tax_rate: The company tax rate picked; sets ``vat_code`` and ``vat_rate``.
        vat_rate: VAT percentage copied from the tax rate when saved.
        item: Product or service the line was filled from, if any.
        revenue_account: Ledger account the net amount will be posted to.
        net_amount: ``quantity * unit_price`` rounded to cents.
    """

    #: Name of the foreign key to the document the line belongs to.
    parent_field = ""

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
        abstract = True
        ordering = ["position", "id"]

    def __str__(self) -> str:
        """Return the description."""
        return self.description

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant from the document, the VAT from the tax rate, and compute the net amount.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.account_id = getattr(self, self.parent_field).account_id
        apply_tax_rate(self)
        self.net_amount = money(self.quantity * self.unit_price)
        super().save(*args, **kwargs)  # type: ignore[arg-type]


def copy_lines[L: models.Model](
    lines: Iterable[Any],
    model: type[L],
    parent: dict[str, models.Model],
    describe: Callable[[str], str] = str,
) -> list[L]:
    """Copy document lines to another kind of document.

    The tax rate is copied, not the percentage, so the new document uses the
    rate that applies now.

    Args:
        lines: Lines of a quote, recurring invoice or invoice.
        model: The line model to create.
        parent: The new document by field name, e.g. ``{"invoice": invoice}``.
        describe: Changes each description, e.g. to fill in the period.

    Returns:
        The saved copies.
    """
    return [
        model._default_manager.create(
            **parent,
            position=pos,
            description=describe(line.description)[:300],
            quantity=line.quantity,
            unit_price=line.unit_price,
            vat_code=line.vat_code,
            tax_rate=line.tax_rate,
            item=line.item,
            revenue_account=line.revenue_account,
        )
        for pos, line in enumerate(lines, start=1)
    ]
