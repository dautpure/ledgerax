"""The property register (OZB) and the vehicle register (MRB)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal
from typing import ClassVar

from django.db import models
from django.db.models import Q

from ledgerax.books.year_end import add_months
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import Bill
from ledgerax.tenancy.models import Company, TenantModel

ZERO = Decimal("0.00")

#: Weeks after the date on an assessment to object to it (Awb art. 6:7).
OBJECTION_WEEKS = 6
#: Months after the date on a municipal assessment to pay it in one term
#: (Gemeentewet art. 246; a municipality may allow longer by instalments).
PAYMENT_MONTHS = 2
#: Days after the start of a road tax period to pay a quarterly bill.
MRB_PAYMENT_DAYS = 30


def _money(label: str, **kwargs: object) -> models.DecimalField:
    """A money field: 18 digits, 2 decimals, default zero.

    Args:
        label: Field label.
        **kwargs: Extra field options (help text).

    Returns:
        The field.
    """
    return models.DecimalField(label, max_digits=18, decimal_places=2, default=ZERO, **kwargs)  # type: ignore[arg-type]


class Property(TenantModel):
    """A building or plot the company owns or uses, on which the municipality levies OZB.

    The owner on 1 January pays the owner's part (eigenarendeel); for a
    non-residential building the user on 1 January also pays the user's part
    (gebruikersdeel). Homes have no user's part.

    Attributes:
        company: The company that pays the tax.
        name: Short name, e.g. "Office Utrecht".
        address: Street and number.
        postal_code: Postal code.
        municipality: Municipality that levies the OZB.
        kind: Non-residential (business premises) or residential.
        role: Whether the company is the owner, the user, or both.
        collector: Supplier that sends the assessment (the municipality or
            its tax office, e.g. BghU); created on the first booking if empty.
        pays_in_instalments: The assessment is paid by direct debit in terms.
        instalments: Number of monthly terms.
        owned_from: First day the company owned or used it.
        owned_until: Last day (sold or moved out).
        notes: Free text.
        created_at: When it was added.
    """

    class Kind(models.TextChoices):
        """Type of property; decides whether there is a user's part."""

        NON_RESIDENTIAL = "non_residential", "Business premises (niet-woning)"
        RESIDENTIAL = "residential", "Home (woning)"

    class Role(models.TextChoices):
        """The company's relation to the property on 1 January."""

        OWNER = "owner", "Owner"
        USER = "user", "User (tenant)"
        OWNER_USER = "owner_user", "Owner and user"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="properties")
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=200)
    postal_code = models.CharField(max_length=12, blank=True)
    municipality = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.NON_RESIDENTIAL)
    role = models.CharField(
        "The company is", max_length=12, choices=Role.choices, default=Role.OWNER_USER
    )
    collector = models.ForeignKey(
        Contact,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Assessment sent by",
        help_text="The municipality or its tax office. Left empty, Ledgerax creates the "
        'supplier "Gemeente <municipality>" when you book the first assessment.',
    )
    pays_in_instalments = models.BooleanField("Paid in instalments by direct debit", default=False)
    instalments = models.PositiveSmallIntegerField("Number of instalments", default=10)
    owned_from = models.DateField("Owned or used since", null=True, blank=True)
    owned_until = models.DateField("Sold or left on", null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["company", "name"]
        verbose_name_plural = "properties"
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=Q(instalments__gte=1, instalments__lte=12),
                name="property_instalments_1_12",
            ),
        ]

    def __str__(self) -> str:
        """Return the name and municipality."""
        return f"{self.name} ({self.municipality})"

    def held_on_1_january(self, year: int) -> bool:
        """Whether the company owned or used it on 1 January, so the OZB of that year is due.

        Args:
            year: Tax year.

        Returns:
            True if the year's assessment is for this company.
        """
        jan1 = dt.date(year, 1, 1)
        if self.owned_from and self.owned_from > jan1:
            return False
        return not (self.owned_until and self.owned_until < jan1)


class PropertyAssessment(TenantModel):
    """The yearly municipal assessment (aanslag gemeentelijke belastingen) of a property.

    It also carries the WOZ value decision (WOZ-beschikking): the value on
    1 January of the year before, on which the OZB is based.

    Attributes:
        estate: The property.
        year: Tax year.
        assessment_date: Date on the assessment (dagtekening); the objection
            and payment terms run from here.
        reference: Assessment number (aanslagnummer).
        woz_value: WOZ value on the assessment.
        ozb_amount: OZB (owner's and user's part together).
        other_amount: Other municipal charges on the same assessment, such as
            sewerage or waste charges (rioolheffing, afvalstoffenheffing).
        objection_filed: An objection to the WOZ value or the tax was sent.
        bill: The draft or approved bill that books it.
        created_at: When it was entered.
    """

    estate = models.ForeignKey(
        Property, on_delete=models.CASCADE, related_name="assessments", verbose_name="property"
    )
    year = models.PositiveSmallIntegerField()
    assessment_date = models.DateField("Date on the assessment")
    reference = models.CharField("Assessment number", max_length=40, blank=True)
    woz_value = models.DecimalField("WOZ value", max_digits=18, decimal_places=2)
    ozb_amount = _money("OZB")
    other_amount = _money(
        "Other municipal charges",
        help_text="Sewerage, waste or other charges on the same assessment, if any.",
    )
    objection_filed = models.BooleanField("Objection sent (bezwaar)", default=False)
    bill = models.ForeignKey(
        Bill, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["estate", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["estate", "year"], name="assessment_one_per_year"),
            models.CheckConstraint(
                condition=Q(woz_value__gte=0, ozb_amount__gte=0, other_amount__gte=0),
                name="assessment_amounts_not_negative",
            ),
        ]

    def __str__(self) -> str:
        """Return "OZB year property"."""
        return f"OZB {self.year} {self.estate.name}"

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the tenant from the property.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.account_id = self.estate.account_id
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def total(self) -> Decimal:
        """Amount on the assessment: OZB plus the other charges."""
        return self.ozb_amount + self.other_amount

    @property
    def objection_deadline(self) -> dt.date:
        """Last day to object: 6 weeks after the date on the assessment."""
        return self.assessment_date + dt.timedelta(weeks=OBJECTION_WEEKS)

    @property
    def payment_due(self) -> dt.date:
        """When it must be paid: in one term, or the last of the instalments."""
        if self.estate.pays_in_instalments:
            return add_months(self.assessment_date, self.estate.instalments)
        return add_months(self.assessment_date, PAYMENT_MONTHS)

    @property
    def ozb_rate(self) -> Decimal | None:
        """The OZB as a percentage of the WOZ value, for a quick sanity check."""
        if not self.woz_value:
            return None
        return (self.ozb_amount / self.woz_value * 100).quantize(Decimal("0.0001"))


class Vehicle(TenantModel):
    """A car, van or other motor vehicle on which road tax (MRB) is due.

    Road tax is due by whoever the vehicle is registered to (kentekenhouder).
    With an operational lease the lease company is registered and pays it,
    so nothing is due by the company; with a financial lease or a vehicle
    bought outright the company pays. Tax periods are three months, counted
    from the date on the registration card.

    Attributes:
        company: The company.
        plate: Registration number (kenteken).
        description: Make and model.
        kind: Car, van, motorcycle, truck or other.
        holding: Owned, financial lease or operational lease.
        periods_start: Date the tax periods count from (date on the
            registration card, or when it was registered to the company).
        payment: Quarterly bill or monthly direct debit.
        quarterly_amount: Road tax per period of three months.
        disposed_on: Sold, returned or deregistered on.
        collector: Supplier the bills are booked to (the Belastingdienst);
            created on the first booking if empty.
        notes: Free text.
        created_at: When it was added.
    """

    class Kind(models.TextChoices):
        """Type of vehicle (decides the rate the Belastingdienst uses)."""

        CAR = "car", "Passenger car"
        VAN = "van", "Van (bestelauto)"
        MOTORCYCLE = "motorcycle", "Motorcycle"
        TRUCK = "truck", "Truck"
        OTHER = "other", "Other"

    class Holding(models.TextChoices):
        """How the company holds the vehicle."""

        OWNED = "owned", "Owned"
        FINANCIAL_LEASE = "financial_lease", "Financial lease (registered to the company)"
        OPERATIONAL_LEASE = "operational_lease", "Operational lease (the lease company pays)"

    class Payment(models.TextChoices):
        """How the Belastingdienst collects the road tax."""

        QUARTERLY = "quarterly", "Bill every 3 months"
        MONTHLY = "monthly", "Monthly by direct debit"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="vehicles")
    plate = models.CharField("Registration number", max_length=12)
    description = models.CharField("Make and model", max_length=100, blank=True)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.CAR)
    holding = models.CharField(
        "Held as", max_length=20, choices=Holding.choices, default=Holding.OWNED
    )
    periods_start = models.DateField(
        "Tax periods start on",
        help_text="The date on the registration card, or the day it was registered to the "
        "company. Each period runs 3 months from there.",
    )
    payment = models.CharField(max_length=10, choices=Payment.choices, default=Payment.QUARTERLY)
    quarterly_amount = _money(
        "Road tax per 3 months",
        help_text="From the Belastingdienst's bill or the MRB calculator.",
    )
    disposed_on = models.DateField("Sold or deregistered on", null=True, blank=True)
    collector = models.ForeignKey(
        Contact,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Bills booked to",
        help_text='Left empty, Ledgerax uses the supplier "Belastingdienst".',
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["company", "plate"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "plate"], name="vehicle_unique_plate"),
            models.CheckConstraint(
                condition=Q(quarterly_amount__gte=0), name="vehicle_amount_not_negative"
            ),
        ]

    def __str__(self) -> str:
        """Return the plate and description."""
        return f"{self.plate} {self.description}".strip()

    def save(self, *args: object, **kwargs: object) -> None:
        """Store the plate in capitals without spaces.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.plate = self.plate.upper().replace(" ", "").replace("-", "")
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def pays_road_tax(self) -> bool:
        """False for an operational lease: the lease company is registered and pays."""
        return self.holding != self.Holding.OPERATIONAL_LEASE

    @property
    def monthly_amount(self) -> Decimal:
        """The monthly direct debit: a third of the quarterly amount in whole euros."""
        return (self.quarterly_amount / 3).quantize(Decimal(1), rounding=ROUND_HALF_UP)

    @property
    def period_amount(self) -> Decimal:
        """What one period of three months costs with the chosen way of paying."""
        if self.payment == self.Payment.MONTHLY:
            return (self.monthly_amount * 3).quantize(ZERO)
        return self.quarterly_amount

    def periods(self, first: dt.date, last: dt.date) -> Iterator[tuple[dt.date, dt.date]]:
        """The tax periods that start between two dates while the company holds the vehicle.

        Args:
            first: Earliest start date.
            last: Latest start date.

        Yields:
            ``(start, end)`` of each period, end inclusive.
        """
        n = 0
        while True:
            start = add_months(self.periods_start, 3 * n)
            if start > last or (self.disposed_on and start > self.disposed_on):
                return
            if start >= first:
                yield start, add_months(self.periods_start, 3 * (n + 1)) - dt.timedelta(days=1)
            n += 1

    def period_containing(self, day: dt.date) -> tuple[dt.date, dt.date] | None:
        """The tax period a date falls in.

        Args:
            day: The date.

        Returns:
            ``(start, end)``, or None before the first period.
        """
        if day < self.periods_start:
            return None
        found = None
        for period in self.periods(self.periods_start, day):
            found = period
        return found
