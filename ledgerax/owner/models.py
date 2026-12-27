"""The owner's yearly income tax inputs, hours log, private use and the move to a BV."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry
from ledgerax.tenancy.models import Company, TenantModel

ZERO = Decimal("0.00")


def _money(verbose_name: str, help_text: str = "") -> models.DecimalField:
    """A money field: 18 digits, 2 decimals, default zero.

    Args:
        verbose_name: Label.
        help_text: Help shown under the field.

    Returns:
        The field.
    """
    return models.DecimalField(
        verbose_name, max_digits=18, decimal_places=2, default=ZERO, help_text=help_text
    )


class IncomeTaxYear(TenantModel):
    """What the owner adds to the ledger for one year's income tax estimate.

    Attributes:
        company: The eenmanszaak or VOF.
        year: Calendar year.
        owner: The entrepreneur whose return this is; their hours count for
            the hours criterion.
        profit_share: Share of the profit that is theirs, 100 for an
            eenmanszaak; a VOF partner enters their share.
        starter: Starter (startersaftrek): no business in at least one of the
            previous five years, and the self-employed deduction claimed at
            most twice in those years.
        job_hours: Hours worked in a job in the same year; the business must
            take more than half the working time (not for starters).
        wages: Wages from a job (box 1), for the brackets and tax credits.
        wage_tax_withheld: Wage tax already withheld on those wages.
        other_income: Other box 1 income, e.g. freelance work outside the
            business (resultaat uit overige werkzaamheden).
        personal_deductions: Personal deductions, e.g. mortgage interest
            (negative own-home income) or gifts.
        non_deductible: Business costs the tax law does not allow, added back
            (e.g. 20% of meals and representation, fines).
        other_adjustments: Other tax corrections to the profit, plus or minus.
        provisional_paid: Paid on the provisional assessment (income tax and Zvw).
        notes: Free text.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="income_tax_years")
    year = models.PositiveSmallIntegerField()
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Entrepreneur",
        help_text="Whose return this is. Their timesheet hours count for the hours criterion.",
    )
    profit_share = models.DecimalField(
        "Your share of the profit (%)",
        max_digits=5,
        decimal_places=2,
        default=Decimal(100),
        help_text="100 for an eenmanszaak; your agreed share in a VOF.",
    )
    starter = models.BooleanField(
        "Starter (startersaftrek)",
        default=False,
        help_text="No business in at least one of the previous 5 years, and the self-employed "
        "deduction used at most twice in those 5 years.",
    )
    job_hours = models.DecimalField(
        "Hours worked in a job this year",
        max_digits=7,
        decimal_places=2,
        default=ZERO,
        help_text="With a job next to the business, more than half your working hours must go "
        "to the business (starters are exempt).",
    )
    wages = _money("Wages from a job (box 1)")
    wage_tax_withheld = _money("Wage tax withheld on those wages")
    other_income = _money(
        "Other box 1 income", "E.g. freelance work outside the business (overige werkzaamheden)."
    )
    personal_deductions = _money(
        "Personal deductions", "E.g. mortgage interest less the notional rental value, gifts."
    )
    non_deductible = _money(
        "Non-deductible business costs",
        "Added back to the profit: e.g. 20% of meals and representation, fines.",
    )
    other_adjustments = _money("Other tax adjustments to the profit", "Plus or minus.")
    provisional_paid = _money(
        "Paid on the provisional assessment",
        "Income tax and Zvw together (voorlopige aanslag) for this year.",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering: ClassVar = ["company", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year"], name="incometaxyear_unique"),
            models.CheckConstraint(
                condition=Q(profit_share__gt=0, profit_share__lte=100),
                name="incometaxyear_share_0_100",
            ),
        ]

    def __str__(self) -> str:
        """Return "Income tax 2026"."""
        return f"Income tax {self.year}"


class HoursEntry(TenantModel):
    """Business hours that are not client work in the timesheets.

    Acquisition, administration, travel and training count for the hours
    criterion just like billable work.

    Attributes:
        company: The business.
        user: Whose hours.
        date: Day.
        hours: Hours, in decimals.
        activity: Kind of work.
        description: What was done.
        created_at: When it was logged.
    """

    class Activity(models.TextChoices):
        """Kinds of non-client business work."""

        ADMIN = "admin", "Administration and bookkeeping"
        ACQUISITION = "acquisition", "Acquisition and networking"
        TRAVEL = "travel", "Business travel"
        TRAINING = "training", "Training and courses"
        PREPARATION = "preparation", "Preparation and research"
        OTHER = "other", "Other business work"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="hours_entries")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    date = models.DateField(default=dt.date.today, db_index=True)
    hours = models.DecimalField(max_digits=5, decimal_places=2)
    activity = models.CharField(max_length=12, choices=Activity.choices, default=Activity.ADMIN)
    description = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar = ["-date", "-id"]
        verbose_name_plural = "hours entries"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(hours__gt=0, hours__lte=24), name="hoursentry_hours_0_24"
            )
        ]

    def __str__(self) -> str:
        """Return "date activity hours"."""
        return f"{self.date:%d-%m-%Y} {self.get_activity_display()} {self.hours} h"


class PrivateUse(TenantModel):
    """One year's private use of business assets, corrected at the year end.

    A car on the business balance sheet that is also driven privately adds
    a percentage of its list price to the profit (bijtelling) and owes VAT
    on private use (box 1d). Part of the phone and internet costs is
    private too.

    Attributes:
        company: The business.
        year: Calendar year.
        car_list_price: The car's list price including VAT and BPM (cataloguswaarde).
        car_zero_emission: Fully electric (lower percentage up to a cap).
        car_months: Months the car was on the books this year.
        car_over_500_km: Driven more than 500 km privately this year.
        car_own_contribution: What the owner paid privately for the private use.
        car_vat_deducted: VAT on the car was deducted, so VAT on private use is due.
        car_vat_by_log: Work out that VAT from the kilometres in the trip log
            instead of the flat percentage of the list price.
        car_vat_input: VAT deducted on the car this year, for that method.
        car_first_use_year: Year the car was first used, for the 1.5% VAT rate
            from the fifth year after that.
        phone_private_percent: Private share of phone and internet costs.
        other_private_use: Other private use to correct, e.g. goods taken for private use.
        entry: The booked correction.
        booked_amount: Total booked to the private account.
        booked_at: When it was booked.
        booked_by: Who booked it.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="private_uses")
    year = models.PositiveSmallIntegerField()
    car_list_price = _money(
        "Car list price (cataloguswaarde)",
        "Including VAT and BPM, as on the registration (RDW). Leave 0 without a business car.",
    )
    car_zero_emission = models.BooleanField("Fully electric (0 g/km CO2)", default=False)
    car_months = models.PositiveSmallIntegerField("Months on the books this year", default=12)
    car_over_500_km = models.BooleanField(
        "Driven more than 500 km privately this year",
        default=True,
        help_text="Below 500 km needs a complete trip log as proof.",
    )
    car_own_contribution = _money(
        "Own contribution", "What you paid privately for the private use, if anything."
    )
    car_vat_deducted = models.BooleanField(
        "VAT on the car was deducted", default=True, help_text="Then VAT on private use is due."
    )
    car_vat_by_log = models.BooleanField(
        "VAT by the kilometres in the trip log",
        default=False,
        db_default=False,
        help_text="Needs a complete log. Commuting counts as private for VAT.",
    )
    car_vat_input = models.DecimalField(
        "VAT deducted on the car this year",
        max_digits=18,
        decimal_places=2,
        default=ZERO,
        db_default=ZERO,
        help_text="Only for VAT by the log: on running costs, plus a fifth of the VAT on the "
        "purchase in the first 5 years.",
    )
    car_first_use_year = models.PositiveSmallIntegerField(
        "Car first used in (year)",
        null=True,
        blank=True,
        help_text="From the 5th year after this, the VAT on private use drops from 2.7% to 1.5%.",
    )
    phone_private_percent = models.DecimalField(
        "Private share of phone and internet (%)",
        max_digits=5,
        decimal_places=2,
        default=ZERO,
    )
    other_private_use = _money(
        "Other private use", "E.g. goods from the business taken for private use (at cost)."
    )
    entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    booked_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    booked_at = models.DateTimeField(null=True, blank=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering: ClassVar = ["company", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year"], name="privateuse_unique"),
            models.CheckConstraint(condition=Q(car_months__lte=12), name="privateuse_months_0_12"),
            models.CheckConstraint(
                condition=Q(phone_private_percent__gte=0, phone_private_percent__lte=100),
                name="privateuse_phone_0_100",
            ),
        ]

    def __str__(self) -> str:
        """Return "Private use 2026"."""
        return f"Private use {self.year}"


class BvConversion(TenantModel):
    """The move of an eenmanszaak or VOF into a BV (omzetting / inbreng).

    Attributes:
        company: The business that moves.
        target: The BV in this account that takes over the business.
        conversion_date: Date from which the business is for the BV's
            account (often 1 January, with retroactive effect).
        method: Tax-neutral (geruisloos) or with tax settlement (ruisend).
        intent_filed_on: When the intention statement or pre-agreement was
            sent to the Belastingdienst.
        deed_signed_on: When the notary signed the deed of incorporation.
        share_capital: Nominal share capital of the BV.
        source_entry: Entry in the eenmanszaak that transfers its balance sheet.
        target_entry: Opening entry in the BV.
        carried_at: When the opening balance was carried over.
        carried_by: Who did it.
        notes: Free text.
        created_at: When the plan was started.
    """

    class Method(models.TextChoices):
        """How the business moves for tax."""

        NEUTRAL = "neutral", "Tax-neutral (geruisloze inbreng)"
        TAXED = "taxed", "With tax settlement (ruisende inbreng)"

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="bv_conversion")
    target = models.ForeignKey(
        Company,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="The BV that takes over",
        help_text="Add the BV under Companies first if it is not in the list.",
    )
    conversion_date = models.DateField(
        "Business moves on",
        help_text="Usually 1 January. From this date the profit is the BV's.",
    )
    method = models.CharField(max_length=10, choices=Method.choices, default=Method.NEUTRAL)
    intent_filed_on = models.DateField(
        "Intention statement sent on",
        null=True,
        blank=True,
        help_text="Intentieverklaring or voorovereenkomst, sent to the Belastingdienst.",
    )
    deed_signed_on = models.DateField("Notary deed signed on", null=True, blank=True)
    share_capital = models.DecimalField(
        "Share capital of the BV",
        max_digits=18,
        decimal_places=2,
        default=Decimal("100.00"),
        help_text="The rest of the net assets goes to share premium (agio).",
    )
    source_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    target_entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    carried_at = models.DateTimeField(null=True, blank=True)
    carried_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.CheckConstraint(condition=Q(share_capital__gt=0), name="bvconversion_capital")
        ]

    def __str__(self) -> str:
        """Return "Move of X into a BV"."""
        return f"Move of {self.company} into a BV"

    @property
    def is_carried(self) -> bool:
        """True once the opening balance was carried over."""
        return self.target_entry_id is not None
