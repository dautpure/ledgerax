"""Shareholders, dividends, Vpb estimates and the fiscal unity for Vpb."""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry
from ledgerax.tenancy.models import Company, TenantModel

ZERO = Decimal("0.00")


def _money(**kwargs: object) -> models.DecimalField:
    """A money field: 18 digits, 2 decimals, default zero.

    Args:
        **kwargs: Extra field options (label, help text).

    Returns:
        The field.
    """
    return models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, **kwargs)  # type: ignore[arg-type]


class Shareholder(TenantModel):
    """A holder of shares in a company (the shareholder register, simplified).

    A group holding is linked by ``holding``; the link is created from the
    group structure (``Company.parent``). Private persons, such as the DGA,
    are added by hand.

    Attributes:
        company: The company whose shares are held.
        name: Shareholder name as on the resolution.
        holding: The group company that holds the shares, if any.
        percentage: Share of the issued capital, e.g. 100.00.
        address: Address printed on the resolution.
        is_director: True if this shareholder is also a director (DGA).
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="shareholders")
    name = models.CharField(max_length=200)
    holding = models.ForeignKey(
        Company,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="shareholdings",
        help_text="Pick the group company if a company in this account holds the shares.",
    )
    percentage = models.DecimalField("Share %", max_digits=5, decimal_places=2)
    address = models.CharField(max_length=200, blank=True)
    is_director = models.BooleanField("Also a director", default=False)

    class Meta:
        ordering = ["company", "-percentage", "name"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(percentage__gt=0, percentage__lte=100),
                name="shareholder_percentage_0_100",
            ),
            models.UniqueConstraint(
                fields=["company", "holding"],
                condition=Q(holding__isnull=False),
                name="shareholder_one_row_per_holding",
            ),
        ]

    def __str__(self) -> str:
        """Return "name (pct%)"."""
        return f"{self.name} ({Decimal(self.percentage).normalize():f}%)"

    @property
    def exempt_from_dividend_tax(self) -> bool:
        """True for a Dutch group holding with at least 5% (inhoudingsvrijstelling)."""
        return self.holding_id is not None and self.percentage >= 5


class Dividend(TenantModel):
    """A dividend decided by the shareholders.

    A draft can be changed freely. Booking it posts the distribution in the
    company (other reserves to dividend payable, dividend tax and group
    current accounts) and, for each group holding, the dividend income in the
    holding's books. Undoing reverses those entries.

    Attributes:
        company: The paying company.
        number: E.g. ``DIV2026-01``.
        fiscal_year: Year whose profit (or reserves) it is paid from.
        decision_date: Date of the shareholders' resolution; the booking date.
        payable_date: Date it is made available (ter beschikking gesteld);
            the dividend tax return is due one month later.
        gross_amount: Total dividend before dividend tax.
        tax_rate: Dividend tax rate, 15% in 2026.
        liquidity_confirmed: The directors confirmed the company can keep
            paying its debts after the payout (uitkeringstoets, art. 2:216 BW).
        distributable: Free reserves just before it was booked.
        status: Draft or booked.
        entry: The company's booking.
        notes: Free text.
        created_by: Who created it.
        booked_at: When it was booked.
        booked_by: Who booked it.
    """

    class Status(models.TextChoices):
        """Lifecycle of a dividend."""

        DRAFT = "draft", "Draft"
        BOOKED = "booked", "Booked"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="dividends")
    number = models.CharField(max_length=20)
    fiscal_year = models.PositiveSmallIntegerField("Paid from the profit of")
    decision_date = models.DateField("Resolution date")
    payable_date = models.DateField("Made available on")
    gross_amount = models.DecimalField("Gross dividend", max_digits=18, decimal_places=2)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("15.00"))
    liquidity_confirmed = models.BooleanField(
        "The directors confirm the company can keep paying its debts after this payout",
        default=False,
    )
    distributable = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    booked_at = models.DateTimeField(null=True, blank=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["company", "-decision_date", "-id"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "number"], name="dividend_unique_number"),
            models.CheckConstraint(condition=Q(gross_amount__gt=0), name="dividend_positive"),
            models.CheckConstraint(
                condition=Q(payable_date__gte=models.F("decision_date")),
                name="dividend_payable_after_decision",
            ),
        ]

    def __str__(self) -> str:
        """Return the number."""
        return self.number

    @property
    def is_booked(self) -> bool:
        """True once the dividend was booked."""
        return self.status == self.Status.BOOKED


class DividendShare(TenantModel):
    """One shareholder's part of a dividend.

    Attributes:
        dividend: The dividend.
        shareholder: Who receives it.
        percentage: Shareholding used for the split.
        gross: Gross amount.
        tax: Dividend tax withheld (zero when exempt).
        net: Amount paid out.
        exempt: True when no dividend tax is withheld.
        holding_entry: The dividend income booked in the group holding.
    """

    dividend = models.ForeignKey(Dividend, on_delete=models.CASCADE, related_name="shares")
    shareholder = models.ForeignKey(Shareholder, on_delete=models.RESTRICT, related_name="+")
    percentage = models.DecimalField(max_digits=5, decimal_places=2)
    gross = _money()
    tax = _money()
    net = _money()
    exempt = models.BooleanField(default=False)
    holding_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )

    class Meta:
        ordering = ["dividend", "-percentage"]

    def __str__(self) -> str:
        """Return "dividend: shareholder"."""
        return f"{self.dividend}: {self.shareholder.name}"


class VpbEstimate(TenantModel):
    """A company's corporate income tax (Vpb) estimate for one year.

    The commercial result comes from the ledger; the user adds the tax
    corrections. Booking it posts the Vpb charge (9500 to 1800) on the last
    day of the year.

    Attributes:
        company: The company.
        year: Financial year (start year).
        non_deductible: Costs the tax law doesn't allow (part of meals and
            representation, fines), added back.
        other_adjustments: Other corrections, plus or minus.
        loss_offset: Losses of earlier years set off against this profit.
        provisional_paid: Paid on provisional assessments (voorlopige aanslagen).
        notes: Free text.
        provision_entry: The booked Vpb charge.
        booked_tax: Amount booked.
        booked_at: When it was booked.
        booked_by: Who booked it.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="vpb_estimates")
    year = models.PositiveSmallIntegerField()
    non_deductible = _money(
        verbose_name="Non-deductible costs",
        help_text="Added back: e.g. the non-deductible part of meals and representation, fines.",
    )
    other_adjustments = _money(
        verbose_name="Other tax adjustments",
        help_text="Plus or minus, e.g. investment deductions (KIA) as a negative amount.",
    )
    loss_offset = _money(
        verbose_name="Losses of earlier years to offset",
        help_text="Losses from earlier years that you set off against this year's profit.",
    )
    provisional_paid = _money(
        verbose_name="Paid on provisional assessments",
        help_text="Total paid on voorlopige aanslagen for this year.",
    )
    notes = models.TextField(blank=True)
    provision_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    booked_tax = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    booked_at = models.DateTimeField(null=True, blank=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["company", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year"], name="vpbestimate_unique"),
            models.CheckConstraint(
                condition=Q(loss_offset__gte=0, non_deductible__gte=0, provisional_paid__gte=0),
                name="vpbestimate_not_negative",
            ),
        ]

    def __str__(self) -> str:
        """Return e.g. "Vpb 2026"."""
        return f"Vpb {self.year}"


class FiscalUnity(TenantModel):
    """A fiscal unity for corporate income tax (fiscale eenheid Vpb).

    The parent (a holding) files one Vpb return for itself and its members;
    the members' profits are added up and dividends between them drop out.

    Attributes:
        parent: The holding that files and pays.
        start_year: First year of the unity.
        created_at: When it was set up.
    """

    parent = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="vpb_unity")
    start_year = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "fiscal unities"

    def __str__(self) -> str:
        """Return e.g. "Fiscal unity Holding B.V."."""
        return f"Fiscal unity {self.parent}"


class FiscalUnityMember(TenantModel):
    """A subsidiary in a Vpb fiscal unity (the parent is not listed here).

    Attributes:
        unity: The fiscal unity.
        company: The subsidiary; a company can be in one unity only.
    """

    unity = models.ForeignKey(FiscalUnity, on_delete=models.CASCADE, related_name="members")
    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name="vpb_unity_membership"
    )

    def __str__(self) -> str:
        """Return "company in unity"."""
        return f"{self.company} in {self.unity}"
