"""Vehicles driven for the business, their trips, and booked kilometre allowances."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from ledgerax.assettax.models import Vehicle
from ledgerax.books.models import JournalEntry
from ledgerax.crm.models import Contact
from ledgerax.tenancy.models import Company, TenantModel

KM0 = Decimal("0.0")


class Car(TenantModel):
    """A vehicle in the mileage log, private or on the business books.

    Attributes:
        company: The business it is driven for.
        driver: Who drives it; their trips are paid to them.
        ownership: Private (allowance per kilometre) or business (needs a
            complete log with odometer readings).
        kind: Car, van, motorcycle, bicycle or other.
        plate: Registration number (kenteken); empty for a bicycle.
        description: Make and model.
        vehicle: The same vehicle in the road tax register, linked by plate.
        used_from: First day it was available to the driver.
        used_until: Last day, once sold or returned.
        start_odometer: Reading on the first day; required for a business vehicle.
        created_at: When it was added.
    """

    class Ownership(models.TextChoices):
        """Whose vehicle it is."""

        PRIVATE = "private", "Private: the business pays an amount per km"
        BUSINESS = "business", "Business: owned or leased by the business"

    class Kind(models.TextChoices):
        """Type of vehicle; the amount per kilometre is the same for all."""

        CAR = "car", "Car"
        VAN = "van", "Van (bestelauto)"
        MOTORCYCLE = "motorcycle", "Motorcycle or scooter"
        BICYCLE = "bicycle", "Bicycle"
        OTHER = "other", "Other"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="mileage_cars")
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    ownership = models.CharField(
        "Whose vehicle", max_length=10, choices=Ownership.choices, default=Ownership.PRIVATE
    )
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.CAR)
    plate = models.CharField(
        "Registration number", max_length=12, blank=True, help_text="Leave empty for a bicycle."
    )
    description = models.CharField("Make and model", max_length=100)
    vehicle = models.ForeignKey(
        Vehicle,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mileage_cars",
        editable=False,
    )
    used_from = models.DateField("In use from", default=dt.date.today)
    used_until = models.DateField("In use until", null=True, blank=True)
    start_odometer = models.PositiveIntegerField(
        "Odometer on the first day (km)",
        null=True,
        blank=True,
        help_text="Required for a business vehicle; the log must follow on from it.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar = ["description", "id"]
        verbose_name = "mileage vehicle"
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "plate"],
                condition=~Q(plate=""),
                name="mileagecar_unique_plate",
            ),
            models.CheckConstraint(
                condition=~Q(ownership="business") | Q(start_odometer__isnull=False),
                name="mileagecar_business_odometer",
            ),
            models.CheckConstraint(
                condition=Q(used_until__isnull=True) | Q(used_until__gte=F("used_from")),
                name="mileagecar_dates_in_order",
            ),
        ]

    def __str__(self) -> str:
        """Return "make and model (plate)"."""
        return f"{self.description} ({self.plate})" if self.plate else self.description

    def save(self, *args: object, **kwargs: object) -> None:
        """Normalise the plate and link the vehicle with the same plate in the register.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.plate = self.plate.upper().replace(" ", "").replace("-", "")
        self.vehicle = (
            Vehicle.objects.filter(company_id=self.company_id, plate=self.plate).first()
            if self.plate and self.is_business
            else None
        )
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def is_business(self) -> bool:
        """True for a vehicle on the business books: every kilometre must be logged."""
        return self.ownership == self.Ownership.BUSINESS


class MileageClaim(TenantModel):
    """A booked kilometre allowance: one driver's private-vehicle trips up to a date.

    Attributes:
        company: The business that pays.
        driver: Who drove.
        year: Calendar year of the trips.
        until: Trips up to and including this date; also the booking date.
        km: Business kilometres.
        rate: Amount per kilometre used.
        amount: Kilometres times the rate.
        entry: The posting.
        booked_at: When it was booked.
        booked_by: Who booked it.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="mileage_claims")
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    year = models.PositiveSmallIntegerField()
    until = models.DateField()
    km = models.DecimalField(max_digits=9, decimal_places=1)
    rate = models.DecimalField(max_digits=5, decimal_places=2)
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    entry = models.OneToOneField(JournalEntry, on_delete=models.RESTRICT, related_name="+")
    booked_at = models.DateTimeField(auto_now_add=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering: ClassVar = ["-until", "-id"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="mileageclaim_amount_positive")
        ]

    def __str__(self) -> str:
        """Return "Mileage allowance until date"."""
        return f"Mileage allowance until {self.until:%d-%m-%Y}"


class Trip(TenantModel):
    """One trip. There and back are two trips, as the Belastingdienst asks.

    Attributes:
        company: The business.
        car: The vehicle.
        driver: Who drove; copied from the vehicle when logged.
        date: Day of the trip.
        kind: Business, commuting or private.
        from_address: Where it started.
        to_address: Where it ended.
        contact: Customer or supplier visited, if any.
        purpose: Why the trip was made.
        start_odometer: Reading at the start.
        end_odometer: Reading at the end.
        distance_km: Kilometres driven, private detour included.
        private_km: Private kilometres in it: a detour (omrijkilometers), or
            the whole distance of a private trip.
        route_note: The route, when it was not the usual one.
        claim: The booked allowance this trip is in; the trip is locked then.
        created_at: When it was logged.
    """

    class Kind(models.TextChoices):
        """Nature of the trip."""

        BUSINESS = "business", "Business"
        COMMUTE = "commute", "Commuting (home to work)"
        PRIVATE = "private", "Private"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="trips")
    car = models.ForeignKey(
        Car, on_delete=models.RESTRICT, related_name="trips", verbose_name="Vehicle"
    )
    driver = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    date = models.DateField(default=dt.date.today, db_index=True)
    kind = models.CharField("Type of trip", max_length=10, choices=Kind.choices, default="business")
    from_address = models.CharField("From", max_length=200, blank=True)
    to_address = models.CharField("To", max_length=200, blank=True)
    contact = models.ForeignKey(
        Contact,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Customer or supplier",
    )
    purpose = models.CharField(max_length=200, blank=True)
    start_odometer = models.PositiveIntegerField("Odometer at start", null=True, blank=True)
    end_odometer = models.PositiveIntegerField("Odometer at end", null=True, blank=True)
    distance_km = models.DecimalField("Distance (km)", max_digits=7, decimal_places=1)
    private_km = models.DecimalField(
        "Private detour (km)", max_digits=7, decimal_places=1, default=KM0
    )
    route_note = models.CharField("Different route", max_length=200, blank=True)
    claim = models.ForeignKey(
        MileageClaim, null=True, blank=True, on_delete=models.RESTRICT, related_name="trips"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar = ["-date", "-start_odometer", "-id"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=Q(distance_km__gt=0), name="trip_distance_positive"),
            models.CheckConstraint(
                condition=Q(private_km__gte=0, private_km__lte=F("distance_km")),
                name="trip_private_within_distance",
            ),
            models.CheckConstraint(
                condition=Q(start_odometer__isnull=True, end_odometer__isnull=True)
                | Q(end_odometer__gt=F("start_odometer")),
                name="trip_odometer_in_order",
            ),
        ]

    def __str__(self) -> str:
        """Return "date distance to address"."""
        where = f" to {self.to_address}" if self.to_address else ""
        return f"{self.date:%d-%m-%Y} {self.distance_km} km{where}"

    def save(self, *args: object, **kwargs: object) -> None:
        """Take the distance from the odometer, and count a private trip as fully private.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if self.start_odometer is not None and self.end_odometer is not None:
            self.distance_km = Decimal(self.end_odometer - self.start_odometer)
        if self.kind == self.Kind.PRIVATE:
            self.private_km = self.distance_km
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def work_km(self) -> Decimal:
        """Kilometres that count as business for the income tax (commuting included)."""
        return self.distance_km - self.private_km

    @property
    def is_locked(self) -> bool:
        """True once the trip is in a booked allowance."""
        return self.claim_id is not None
