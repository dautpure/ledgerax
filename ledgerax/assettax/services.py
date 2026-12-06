"""Calendar deadlines and draft bills for OZB and road tax.

Deadlines (see :func:`calendar_tasks`):

* OZB, per property held on 1 January: enter the assessment by 31 March
  (municipalities send it in February); check the WOZ value and object within
  6 weeks of the date on the assessment; pay within 2 months, or check the
  direct debit runs when it is paid in instalments.
* Road tax, per vehicle registered to the company and paid by quarterly
  bill: pay within 30 days after each period of 3 months starts. A monthly
  direct debit needs no reminder.

Booking makes a *draft* supplier bill (no VAT) on 4110 (property taxes) or
4210 (road tax). The person checks it, attaches the assessment and approves it
on the Bills screen, then links the payment on the bank screen like any bill.
Payment deadlines tick themselves off when that bill is marked paid.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.urls import reverse

from ledgerax.assettax.models import MRB_PAYMENT_DAYS, Property, PropertyAssessment, Vehicle
from ledgerax.books.chart import system_account
from ledgerax.books.posting import PostingError
from ledgerax.books.tax import default_tax_rate
from ledgerax.books.vat import VatCode
from ledgerax.books.year_end import add_months
from ledgerax.core import audit
from ledgerax.crm.models import Contact
from ledgerax.purchases.models import Bill, BillLine
from ledgerax.purchases.services import recalculate
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.compliance.calendar import Wanted
    from ledgerax.users.models import User

#: Day of the year by which the OZB assessment should have arrived.
ASSESSMENT_EXPECTED = (3, 31)


def _supplier(company: Company, name: str, terms: int) -> Contact:
    """Find or create a supplier by name (the municipality or the Belastingdienst).

    Args:
        company: The company.
        name: Supplier name.
        terms: Payment terms in days for a new supplier.

    Returns:
        The contact, marked as a supplier.
    """
    found = Contact.objects.filter(company=company, name__iexact=name).first()
    if found:
        if not found.is_supplier:
            found.is_supplier = True
            found.save(update_fields=["is_supplier"])
        return found
    return Contact.objects.create(
        account_id=company.account_id,
        company=company,
        name=name,
        is_customer=False,
        is_supplier=True,
        country="NL",
        payment_terms_days=terms,
    )


def property_collector(prop: Property) -> Contact:
    """The supplier that sends a property's assessment, creating "Gemeente X" if none is set.

    Args:
        prop: The property.

    Returns:
        The contact (saved on the property).
    """
    if prop.collector_id is None:
        prop.collector = _supplier(prop.company, f"Gemeente {prop.municipality}", 60)
        prop.save(update_fields=["collector"])
    return prop.collector  # type: ignore[return-value]


def vehicle_collector(vehicle: Vehicle) -> Contact:
    """The supplier road tax bills are booked to, creating "Belastingdienst" if none is set.

    Args:
        vehicle: The vehicle.

    Returns:
        The contact (saved on the vehicle).
    """
    if vehicle.collector_id is None:
        vehicle.collector = _supplier(vehicle.company, "Belastingdienst", MRB_PAYMENT_DAYS)
        vehicle.save(update_fields=["collector"])
    return vehicle.collector  # type: ignore[return-value]


def _no_vat_line(bill: Bill, position: int, text: str, key: str, amount: Decimal) -> None:
    """Add one cost line without VAT to a bill.

    Args:
        bill: The bill.
        position: Sort order.
        text: Description.
        key: System key of the cost account.
        amount: Net amount (taxes carry no VAT).
    """
    company = bill.company
    BillLine.objects.create(
        account_id=bill.account_id,
        bill=bill,
        position=position,
        description=text[:300],
        expense_account=system_account(company, key),
        tax_rate=default_tax_rate(company, VatCode.PURCHASE_NONE),
        net_amount=amount,
    )


def book_assessment(assessment: PropertyAssessment, user: User | None = None) -> Bill:
    """Prepare a draft bill for an OZB assessment.

    Args:
        assessment: The assessment.
        user: Who books it.

    Returns:
        The draft bill, linked to the assessment.

    Raises:
        PostingError: If it already has a bill or the amount is zero.
    """
    if assessment.bill_id:
        raise PostingError("This assessment already has a bill.")
    if not assessment.total:
        raise PostingError("Enter the amounts on the assessment first.")
    prop = assessment.estate
    company = prop.company
    with transaction.atomic():
        contact = property_collector(prop)
        ref = (assessment.reference or f"OZB {assessment.year} {prop.name}")[:60]
        if Bill.objects.filter(company=company, contact=contact, supplier_reference=ref).exists():
            raise PostingError(f"A bill with number {ref} already exists for {contact}.")
        bill = Bill.objects.create(
            account_id=company.account_id,
            company=company,
            contact=contact,
            supplier_reference=ref,
            bill_date=assessment.assessment_date,
            due_date=assessment.payment_due,
            notes=f"Municipal assessment {assessment.year} for {prop}. WOZ value "
            f"{assessment.woz_value}. Object by {assessment.objection_deadline:%d-%m-%Y}.",
        )
        if assessment.ozb_amount:
            _no_vat_line(
                bill,
                1,
                f"Onroerendezaakbelasting {assessment.year} {prop.name}",
                "property_tax",
                assessment.ozb_amount,
            )
        if assessment.other_amount:
            _no_vat_line(
                bill,
                2,
                f"Other municipal charges {assessment.year} {prop.name}",
                "property_tax",
                assessment.other_amount,
            )
        recalculate(bill)
        assessment.bill = bill
        assessment.save(update_fields=["bill"])
        audit.record("create", obj=bill, summary=f"Draft bill for {assessment}")
    return bill


def road_tax_reference(vehicle: Vehicle, start: dt.date) -> str:
    """The supplier invoice number used for one road tax period.

    Args:
        vehicle: The vehicle.
        start: First day of the period.

    Returns:
        E.g. ``MRB AB123C 2026-03-01``.
    """
    return f"MRB {vehicle.plate} {start:%Y-%m-%d}"


def road_tax_bills(vehicle: Vehicle) -> dict[str, Bill]:
    """The bills already made for a vehicle's road tax, by reference.

    Args:
        vehicle: The vehicle.

    Returns:
        ``{supplier_reference: bill}``.
    """
    prefix = f"MRB {vehicle.plate} "
    return {
        b.supplier_reference: b
        for b in Bill.objects.filter(company=vehicle.company, supplier_reference__startswith=prefix)
    }


def book_road_tax(vehicle: Vehicle, start: dt.date, user: User | None = None) -> Bill:
    """Prepare a draft bill for one road tax period of a vehicle.

    Args:
        vehicle: The vehicle.
        start: First day of the period (must be one of its period starts).
        user: Who books it.

    Returns:
        The draft bill.

    Raises:
        PostingError: If the company doesn't pay road tax on it, the date is
            not a period start, the amount is zero, or the period is booked.
    """
    if not vehicle.pays_road_tax:
        raise PostingError("The lease company pays the road tax on this vehicle.")
    period = vehicle.period_containing(start)
    if period is None or period[0] != start:
        raise PostingError("Pick the first day of a road tax period.")
    if not vehicle.period_amount:
        raise PostingError("Enter the road tax per 3 months first.")
    company = vehicle.company
    ref = road_tax_reference(vehicle, start)
    with transaction.atomic():
        if Bill.objects.filter(company=company, supplier_reference=ref).exists():
            raise PostingError(f"Road tax from {start:%d-%m-%Y} is already booked.")
        contact = vehicle_collector(vehicle)
        bill = Bill.objects.create(
            account_id=company.account_id,
            company=company,
            contact=contact,
            supplier_reference=ref,
            bill_date=start,
            due_date=start + dt.timedelta(days=MRB_PAYMENT_DAYS),
            notes="Collected monthly by direct debit."
            if vehicle.payment == Vehicle.Payment.MONTHLY
            else "",
        )
        _no_vat_line(
            bill,
            1,
            f"Motorrijtuigenbelasting {vehicle.plate} {start:%d-%m-%Y} to {period[1]:%d-%m-%Y}",
            "road_tax",
            vehicle.period_amount,
        )
        recalculate(bill)
        audit.record("create", obj=bill, summary=f"Draft road tax bill for {vehicle}")
    return bill


def _paid(bill: Bill | None) -> tuple[bool, dt.date | None]:
    """Whether a bill is paid, and when.

    Args:
        bill: The bill, if any.

    Returns:
        ``(done, done_on)`` for a calendar task.
    """
    if bill and bill.status == Bill.Status.PAID:
        return True, bill.paid_on
    return False, None


def calendar_tasks(company: Company, years: range) -> list[Wanted]:
    """The OZB and road tax deadlines of a company for some calendar years.

    Args:
        company: The company.
        years: Calendar years to cover.

    Returns:
        The tasks, unsaved.
    """
    from ledgerax.compliance.calendar import Wanted
    from ledgerax.compliance.models import ComplianceTask

    k = ComplianceTask.Kind
    out: list[Wanted] = []
    props = list(Property.objects.filter(company=company))
    found = {
        (a.estate_id, a.year): a
        for a in PropertyAssessment.objects.filter(
            estate__in=props, year__in=list(years)
        ).select_related("bill", "estate")
    }
    for prop in props:
        link = reverse("assettax:property", args=[prop.pk])
        for year in years:
            if not prop.held_on_1_january(year):
                continue
            a = found.get((prop.pk, year))
            out.append(
                Wanted(
                    key=f"ozb-{prop.pk}-{year}",
                    kind=k.OZB,
                    title=f"Enter the OZB assessment {year} for {prop.name}",
                    due_date=dt.date(year, *ASSESSMENT_EXPECTED),
                    period_label=str(year),
                    detail=f"The municipality of {prop.municipality} sends the assessment and "
                    "WOZ value in February. Enter it, attach it, and Ledgerax plans the "
                    "objection and payment dates.",
                    link=link,
                    done=a is not None,
                    done_on=a.created_at.date() if a else None,
                )
            )
            if a is None:
                continue
            out.append(
                Wanted(
                    key=f"ozb-{prop.pk}-{year}-woz",
                    kind=k.OZB,
                    title=f"Check the WOZ value {year} of {prop.name} (last day to object)",
                    due_date=a.objection_deadline,
                    period_label=str(year),
                    detail="Objections (bezwaar) to the WOZ value or the tax must reach the "
                    "municipality within 6 weeks of the date on the assessment.",
                    link=link,
                    done=True if a.objection_filed else None,
                    done_on=a.assessment_date if a.objection_filed else None,
                )
            )
            done, done_on = _paid(a.bill)
            if prop.pays_in_instalments:
                title = f"OZB {year} for {prop.name}: last of {prop.instalments} instalments"
                detail = "The municipality collects the instalments by direct debit. Keep "
                "enough on the account and link each debit to the bill."
            else:
                title = f"Pay the OZB assessment {year} for {prop.name}"
                detail = "Pay within 2 months of the date on the assessment, also when you object."
            out.append(
                Wanted(
                    key=f"ozb-{prop.pk}-{year}-pay",
                    kind=k.OZB,
                    title=title,
                    due_date=a.payment_due,
                    period_label=str(year),
                    detail=detail,
                    link=reverse("purchases:bill_detail", args=[a.bill_id]) if a.bill_id else link,
                    done=done,
                    done_on=done_on,
                )
            )
    first, last = dt.date(years.start, 1, 1), dt.date(years.stop - 1, 12, 31)
    for vehicle in Vehicle.objects.filter(company=company, payment=Vehicle.Payment.QUARTERLY):
        if not vehicle.pays_road_tax:
            continue
        bills = road_tax_bills(vehicle)
        for start, end in vehicle.periods(first, last):
            bill = bills.get(road_tax_reference(vehicle, start))
            done, done_on = _paid(bill)
            out.append(
                Wanted(
                    key=f"mrb-{vehicle.pk}-{start:%Y%m%d}",
                    kind=k.MRB,
                    title=f"Pay the road tax for {vehicle.plate} "
                    f"({start:%d-%m-%Y} to {end:%d-%m-%Y})",
                    due_date=start + dt.timedelta(days=MRB_PAYMENT_DAYS),
                    period_label=f"{start:%m-%Y}",
                    detail="The payment must reach the Belastingdienst within 30 days after "
                    "the period starts. A monthly direct debit avoids these reminders.",
                    link=reverse("purchases:bill_detail", args=[bill.pk])
                    if bill
                    else reverse("assettax:vehicle", args=[vehicle.pk]),
                    done=done,
                    done_on=done_on,
                )
            )
    return out


def next_period(vehicle: Vehicle, today: dt.date | None = None) -> tuple[dt.date, dt.date] | None:
    """The first road tax period that starts today or later.

    Args:
        vehicle: The vehicle.
        today: Reference date (defaults to today).

    Returns:
        ``(start, end)``, or None once the vehicle is gone.
    """
    today = today or dt.date.today()
    return next(vehicle.periods(today, add_months(today, 4)), None)
