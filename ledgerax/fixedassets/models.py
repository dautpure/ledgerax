"""The fixed asset register and the booked depreciation per year."""

from __future__ import annotations

from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.tenancy.models import Company, TenantModel

ZERO = Decimal("0.00")


class FixedAsset(TenantModel):
    """A business asset that lasts longer than a year and is depreciated.

    Attributes:
        company: The company that owns it.
        name: What it is, e.g. "MacBook Pro 16".
        ledger_account: Balance sheet account it stands on (0200, 0210, 0290).
        purchase_date: When it was bought or taken into use; depreciation
            starts in that month.
        cost: Purchase price excluding deductible VAT.
        residual_value: What it is expected to be worth at the end.
        useful_life_years: Years over which it is depreciated.
        kia_eligible: Counts for the small-investment deduction (KIA). Not
            for passenger cars, homes, land or assets mainly leased out.
        disposed_on: Sold or scrapped on; depreciation stops that month.
        notes: Free text.
        created_at: When it was added.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="fixed_assets")
    name = models.CharField(max_length=120)
    ledger_account = models.ForeignKey(
        LedgerAccount,
        on_delete=models.RESTRICT,
        related_name="+",
        verbose_name="Balance sheet account",
        limit_choices_to={"type": LedgerAccount.Type.ASSET},
    )
    purchase_date = models.DateField("Bought or taken into use on")
    cost = models.DecimalField("Purchase price (excl. VAT)", max_digits=18, decimal_places=2)
    residual_value = models.DecimalField(
        "Residual value", max_digits=18, decimal_places=2, default=ZERO
    )
    useful_life_years = models.PositiveSmallIntegerField("Useful life (years)", default=5)
    kia_eligible = models.BooleanField(
        "Counts for the small-investment deduction (KIA)",
        default=True,
        help_text="Not for passenger cars (except zero-emission taxis), homes, land, or assets "
        "bought from a related party.",
    )
    disposed_on = models.DateField("Sold or scrapped on", null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar = ["company", "purchase_date", "id"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=Q(cost__gt=0), name="fixedasset_cost_positive"),
            models.CheckConstraint(
                condition=Q(residual_value__gte=0) & Q(residual_value__lt=models.F("cost")),
                name="fixedasset_residual_below_cost",
            ),
            models.CheckConstraint(
                condition=Q(useful_life_years__gte=1, useful_life_years__lte=50),
                name="fixedasset_life_1_50",
            ),
        ]

    def __str__(self) -> str:
        """Return the asset's name."""
        return self.name

    @property
    def depreciable(self) -> Decimal:
        """Cost minus residual value: what is written off over the useful life."""
        return self.cost - self.residual_value

    @property
    def yearly_rate(self) -> Decimal:
        """Depreciation per full year as a share of the cost, e.g. 0.20."""
        return self.depreciable / self.useful_life_years / self.cost


class DepreciationRun(TenantModel):
    """The depreciation of one financial year, booked as one journal entry.

    Attributes:
        company: The company.
        year: Financial year (start year).
        entry: The booked entry (4800 depreciation to the asset accounts).
        amount: Total booked.
        booked_at: When it was booked.
        booked_by: Who booked it.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="depreciation_runs")
    year = models.PositiveSmallIntegerField()
    entry = models.OneToOneField(JournalEntry, on_delete=models.RESTRICT, related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    booked_at = models.DateTimeField(auto_now_add=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering: ClassVar = ["company", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year"], name="depreciationrun_one_per_year")
        ]

    def __str__(self) -> str:
        """Return "Depreciation FY2026"."""
        return f"Depreciation FY{self.year}"
