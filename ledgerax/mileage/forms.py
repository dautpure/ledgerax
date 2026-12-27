"""Forms of the mileage log."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from django import forms

from ledgerax.crm.models import Contact
from ledgerax.mileage.models import KM0, Car, Trip
from ledgerax.mileage.services import last_reading
from ledgerax.tenancy.models import Company, Membership
from ledgerax.users.models import User
from ledgerax.web.forms import DateInput, StyledFormMixin


class CarForm(StyledFormMixin, forms.ModelForm):
    """Add or change a vehicle in the log."""

    class Meta:
        model = Car
        fields = (
            "ownership",
            "kind",
            "description",
            "plate",
            "driver",
            "used_from",
            "used_until",
            "start_odometer",
        )
        widgets = {"used_from": DateInput(), "used_until": DateInput()}

    def __init__(self, *args: Any, company: Company, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        ids = Membership.objects.filter(company=company).values_list("user_id", flat=True)
        self.fields["driver"].queryset = User.objects.filter(  # type: ignore[attr-defined]
            pk__in={*ids, self.instance.driver_id} - {None}
        ).order_by("email")
        if self.instance.pk and self.instance.trips.exists():
            # Changing it would turn allowance trips into log trips or back.
            self.fields["ownership"].disabled = True

    def clean_plate(self) -> str:
        """Normalise the plate and refuse a duplicate.

        Returns:
            The plate in capitals without spaces or dashes.

        Raises:
            forms.ValidationError: If the vehicle is already in the log.
        """
        plate = self.cleaned_data["plate"].upper().replace(" ", "").replace("-", "")
        same = Car.objects.filter(company=self.company, plate=plate).exclude(pk=self.instance.pk)
        if plate and same.exists():
            raise forms.ValidationError("This vehicle is already in the log.")
        return str(plate)

    def clean(self) -> dict[str, Any]:
        """Check the dates, and what a business vehicle needs.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        start, end = data.get("used_from"), data.get("used_until")
        if start and end and end < start:
            self.add_error("used_until", "Can't be before the first day.")
        if data.get("ownership") == Car.Ownership.BUSINESS:
            if data.get("start_odometer") is None and "start_odometer" not in self.errors:
                self.add_error("start_odometer", "Enter the reading on the first day.")
            if not data.get("plate") and "plate" not in self.errors:
                self.add_error("plate", "The log of a business vehicle must show its plate.")
        if self.instance.pk and start:
            trips = self.instance.trips
            if trips.filter(date__lt=start).exists():
                self.add_error("used_from", "There are trips before this date.")
            if end and trips.filter(date__gt=end).exists():
                self.add_error("used_until", "There are trips after this date.")
        return data


class TripForm(StyledFormMixin, forms.ModelForm):
    """Log or change a trip; a new trip can add the way back too."""

    return_trip = forms.BooleanField(
        label="Add the way back too",
        required=False,
        help_text="A second trip with the same distance, on the same day.",
    )

    class Meta:
        model = Trip
        fields = (
            "car",
            "date",
            "kind",
            "contact",
            "from_address",
            "to_address",
            "distance_km",
            "start_odometer",
            "end_odometer",
            "purpose",
            "private_km",
            "route_note",
        )
        widgets = {"date": DateInput()}
        help_texts = {
            "private_km": "Extra private kilometres within this trip.",
            "route_note": "Only if you did not take the usual route.",
        }

    def __init__(self, *args: Any, company: Company, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.company = company
        self.fields["car"].queryset = Car.objects.filter(company=company)  # type: ignore[attr-defined]
        self.fields["contact"].queryset = Contact.objects.filter(  # type: ignore[attr-defined]
            company=company, is_active=True
        )
        self.fields["distance_km"].required = False
        self.fields["private_km"].required = False
        for name in ("distance_km", "private_km"):
            self.fields[name].widget.attrs.update({"min": "0", "step": "0.1"})
        for name in ("from_address", "to_address"):
            self.fields[name].widget.attrs.update({"list": f"{name}-list", "autocomplete": "off"})
        if self.instance.pk:
            del self.fields["return_trip"]
        if self.instance.kind == Trip.Kind.PRIVATE:
            # Stored as fully private; that is not a detour within the trip.
            self.initial["private_km"] = KM0

    def clean_private_km(self) -> Decimal:
        """Read an empty detour as zero.

        Returns:
            The private kilometres.
        """
        return self.cleaned_data.get("private_km") or KM0

    def clean(self) -> dict[str, Any]:
        """Work out the readings and distance, and check them against the log.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        car, day = data.get("car"), data.get("date")
        if not car or not day or self.errors:
            return data
        if day > dt.date.today():
            self.add_error("date", "Log a trip after you made it.")
        if day < car.used_from or (car.used_until and day > car.used_until):
            self.add_error("date", "The vehicle was not in use on this day.")
        if data["kind"] != Trip.Kind.PRIVATE:
            for name in ("from_address", "to_address"):
                if not data.get(name):
                    self.add_error(name, "Needed for a business or commuting trip.")
        if data["kind"] == Trip.Kind.BUSINESS and not (data.get("purpose") or data.get("contact")):
            self.add_error("purpose", "Say why you went, or pick the customer.")
        if not self.errors:
            self._readings(data, car)
        km = data.get("distance_km")
        if not self.errors and km and data["private_km"] > km:
            self.add_error("private_km", "Can't be more than the distance.")
        return data

    def _readings(self, data: dict[str, Any], car: Car) -> None:
        """Fill in the readings or the distance from each other.

        Args:
            data: Cleaned data, changed in place.
            car: The vehicle.
        """
        start, end, km = data.get("start_odometer"), data.get("end_odometer"), data["distance_km"]
        if car.is_business and start is None and not self.instance.pk:
            start = last_reading(car, before=data["date"] + dt.timedelta(days=1))
        if start is not None and end is None and km:
            end = start + int(km.to_integral_value())
        if start is None or end is None:
            if car.is_business or start is not None or end is not None:
                self.add_error(
                    "end_odometer", "Enter the odometer at the start and end, or the distance."
                )
            elif not km or km <= 0:
                self.add_error("distance_km", "Enter the distance.")
            return
        if end <= start:
            self.add_error("end_odometer", f"Must be more than the start ({start} km).")
            return
        if car.start_odometer is not None and start < car.start_odometer:
            self.add_error("start_odometer", f"The log starts at {car.start_odometer} km.")
        last = end
        if data.get("return_trip"):
            last += end - start - int(data["private_km"])
        clash = (
            car.trips.filter(start_odometer__lt=last, end_odometer__gt=start)
            .exclude(pk=self.instance.pk)
            .first()
        )
        if clash:
            self.add_error(
                "start_odometer",
                f"Overlaps the trip on {clash.date:%d-%m-%Y} "
                f"({clash.start_odometer} to {clash.end_odometer} km).",
            )
        data.update(start_odometer=start, end_odometer=end, distance_km=Decimal(end - start))

    def save_trips(self) -> list[Trip]:
        """Save the trip, and the way back when asked for.

        Returns:
            The saved trips.
        """
        trip = self.save(commit=False)
        trip.account_id, trip.company = self.company.account_id, self.company
        if not trip.pk or "car" in self.changed_data:
            trip.driver = trip.car.driver
        trip.save()
        if not self.cleaned_data.get("return_trip"):
            return [trip]
        back = Trip(
            account_id=trip.account_id,
            company=trip.company,
            car=trip.car,
            driver=trip.driver,
            date=trip.date,
            kind=trip.kind,
            contact=trip.contact,
            purpose=trip.purpose,
            from_address=trip.to_address,
            to_address=trip.from_address,
            distance_km=trip.work_km or trip.distance_km,
        )
        if trip.end_odometer is not None:
            back.start_odometer = trip.end_odometer
            back.end_odometer = trip.end_odometer + int(back.distance_km)
        back.save()
        return [trip, back]


class BookForm(StyledFormMixin, forms.Form):
    """Up to which date to book the allowance."""

    until = forms.DateField(widget=DateInput(), label="Book trips up to and including")
    driver = forms.IntegerField(required=False, widget=forms.HiddenInput())
