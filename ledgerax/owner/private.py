"""The private account of a sole proprietor: withdrawals, deposits and private use.

Money the owner takes out of the business for private use is a **private
withdrawal** (privé-opname, 0710); private money put in, or a business cost
paid from a private account, is a **private deposit** (privé-storting,
0720). Neither is a cost or income: they change the owner's capital, and at
the year end the closing entry moves both into it.

Business assets used privately are corrected once a year
(:func:`book_private_use`): the car addition (bijtelling) and the private
share of phone costs lower the costs (4590), and the VAT on private use of
the car is owed in box 1d of the last VAT return of the year. All of it is
booked against private withdrawals.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, JournalLine, LedgerAccount
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.vat import VatCode
from ledgerax.books.year_end import year_bounds
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.fixedassets.services import schedule
from ledgerax.mileage.services import CarLog, business_logs
from ledgerax.owner.models import PrivateUse
from ledgerax.owner.rates import percent, rates_for
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.status import can_deduct_vat

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: VAT on private use of a car, as a share of the list price.
CAR_VAT_RATE = Decimal("0.027")
#: Lower rate from the fifth year after the year the car was first used.
CAR_VAT_RATE_OLD = Decimal("0.015")
#: Account code of phone and internet costs in the default chart.
PHONE_ACCOUNT = "4320"
#: Account code of vehicles in the default chart (depreciation counts as car costs).
VEHICLE_ACCOUNT = "0290"


def private_lines(company: Company, start: dt.date, end: dt.date) -> list[JournalLine]:
    """Every line on the private accounts in a period, newest first.

    Args:
        company: The business.
        start: First day.
        end: Last day.

    Returns:
        The lines with their entries, closing entries left out.
    """
    return list(
        JournalLine.objects.filter(
            entry__company=company,
            entry__date__gte=start,
            entry__date__lte=end,
            ledger_account__system_key__in=("private_withdrawals", "private_deposits"),
        )
        .exclude(entry__source=JournalEntry.Source.CLOSING)
        .select_related("entry", "ledger_account")
        .order_by("-entry__date", "-entry_id")
    )


def record_movement(
    company: Company,
    *,
    date: dt.date,
    kind: str,
    amount: Decimal,
    via: str,
    description: str = "",
    user: User | None = None,
) -> JournalEntry:
    """Book a private withdrawal or deposit paid in cash or from a bank without statement import.

    Bank lines that are imported are linked to 0710 or 0720 on the bank
    screen instead, so nothing is booked twice.

    Args:
        company: The business.
        date: Date.
        kind: ``"withdrawal"`` or ``"deposit"``.
        amount: Positive amount.
        via: ``"cash"`` or ``"bank"``.
        description: What it was for.
        user: Who books it.

    Returns:
        The posted entry.

    Raises:
        PostingError: For a zero amount, an unknown kind, or a closed year.
    """
    if amount <= 0:
        raise PostingError("Enter an amount above zero.")
    if kind not in ("withdrawal", "deposit"):
        raise PostingError("Choose a withdrawal or a deposit.")
    money_account = system_account(company, via)
    if kind == "withdrawal":
        private = system_account(company, "private_withdrawals")
        lines = [Line(private, debit=amount), Line(money_account, credit=amount)]
        text = description or "Private withdrawal"
    else:
        private = system_account(company, "private_deposits")
        lines = [Line(money_account, debit=amount), Line(private, credit=amount)]
        text = description or "Private deposit"
    with transaction.atomic():
        entry = post_entry(company, date, text, lines, source=JournalEntry.Source.OWNER, user=user)
        audit.record("private.record", obj=entry, summary=f"{text}: {amount}")
    return entry


def _balance(company: Company, start: dt.date, end: dt.date, **filters: object) -> Decimal:
    """Debit-minus-credit on matching accounts in a period, without closing entries.

    Args:
        company: The business.
        start: First day.
        end: Last day.
        **filters: Lookups on ``ledger_account``.

    Returns:
        The balance.
    """
    agg = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__date__gte=start,
            entry__date__lte=end,
            **{f"ledger_account__{k}": v for k, v in filters.items()},
        )
        .exclude(entry__source=JournalEntry.Source.CLOSING)
        .exclude(entry__reference__startswith="PRIVUSE")
        .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    return agg["d"] - agg["c"]


@dataclass
class PrivateUseCalculation:
    """The year-end private use correction worked out.

    Attributes:
        row: The stored inputs.
        car_costs: Car costs of the year (4200 plus depreciation of vehicles).
        car_percent: Addition percentage used for the part up to the cap.
        car_addition_full: Addition before the cap on the car costs.
        car_addition: Addition booked, at most the car costs.
        car_vat_rate: VAT rate on the list price (2.7% or 1.5%).
        car_vat: VAT on private use of the car (box 1d).
        phone_costs: Phone and internet costs of the year.
        phone: Private share of the phone costs.
        charges_vat: False for a business under the KOR or without VAT.
        logs: Trip logs of the business vehicles driven this year.
        vat_from_log: The car VAT follows the kilometres in the trip log.
        notes: Explanations shown with the figures.
    """

    row: PrivateUse
    car_costs: Decimal
    car_percent: Decimal
    car_addition_full: Decimal
    car_addition: Decimal
    car_vat_rate: Decimal
    car_vat: Decimal
    phone_costs: Decimal
    phone: Decimal
    charges_vat: bool
    logs: list[CarLog] = field(default_factory=list)
    vat_from_log: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def log(self) -> CarLog | None:
        """The trip log of the car, when exactly one business vehicle has one."""
        return self.logs[0] if len(self.logs) == 1 else None

    @property
    def car_percent_text(self) -> str:
        """The addition percentage as text, e.g. "22"."""
        return percent(self.car_percent)

    @property
    def car_vat_percent(self) -> str:
        """The VAT rate on the list price as text, e.g. "2.7"."""
        return percent(self.car_vat_rate)

    @property
    def cost_correction(self) -> Decimal:
        """Total taken off the costs (car addition, phone, other)."""
        return self.car_addition + self.phone + self.row.other_private_use

    @property
    def total(self) -> Decimal:
        """Total booked to private withdrawals, VAT included."""
        return self.cost_correction + self.car_vat


def private_use_for(company: Company, year: int) -> PrivateUse:
    """Return the private use inputs of a year, copying last year's car on first use.

    Args:
        company: The business.
        year: Calendar year.

    Returns:
        The inputs.
    """
    row = PrivateUse.objects.filter(company=company, year=year).first()
    if row:
        return row
    last = PrivateUse.objects.filter(company=company, year__lt=year).first()
    copy = (
        {
            "car_list_price": last.car_list_price,
            "car_zero_emission": last.car_zero_emission,
            "car_over_500_km": last.car_over_500_km,
            "car_vat_deducted": last.car_vat_deducted,
            "car_vat_by_log": last.car_vat_by_log,
            "car_first_use_year": last.car_first_use_year,
            "phone_private_percent": last.phone_private_percent,
        }
        if last
        else {}
    )
    return PrivateUse.objects.create(
        account_id=company.account_id, company=company, year=year, **copy
    )


def calculate_private_use(row: PrivateUse) -> PrivateUseCalculation:
    """Work out the private use correction of a year.

    Args:
        row: The inputs.

    Returns:
        The calculation.
    """
    company = row.company
    start, end = year_bounds(company, row.year)
    rates, _ = rates_for(row.year)
    months = Decimal(row.car_months) / 12
    vehicles_depr = sum(
        (
            r.depreciation
            for r in schedule(company, row.year).rows
            if r.asset.ledger_account.code == VEHICLE_ACCOUNT
        ),
        ZERO,
    )
    car_costs = _balance(company, start, end, system_key="car_costs") + vehicles_depr
    price = row.car_list_price
    if row.car_zero_emission:
        low = min(price, rates.car.zero_emission_cap)
        yearly = low * rates.car.zero_emission + (price - low) * rates.car.standard
        percent = rates.car.zero_emission
    else:
        yearly = price * rates.car.standard
        percent = rates.car.standard
    has_car = price > 0 and row.car_months > 0
    full = money(yearly * months) if has_car and row.car_over_500_km else ZERO
    full = max(full - row.car_own_contribution, ZERO)
    addition = min(full, max(car_costs, ZERO))
    old = bool(row.car_first_use_year and row.year >= row.car_first_use_year + 5)
    vat_rate = CAR_VAT_RATE_OLD if old else CAR_VAT_RATE
    charges_vat = can_deduct_vat(company, dt.date(row.year, 12, 31))
    logs = business_logs(company, row.year)
    log = logs[0] if len(logs) == 1 else None
    vat_from_log = bool(row.car_vat_by_log and log and log.complete)
    vat_due = has_car and row.car_vat_deducted and charges_vat
    car_vat = ZERO
    if vat_due and vat_from_log and log:
        car_vat = money(row.car_vat_input * log.vat_private_share)
    elif vat_due and row.car_over_500_km:
        car_vat = money(price * vat_rate * months)
    phone_account = LedgerAccount.objects.filter(company=company, code=PHONE_ACCOUNT).first()
    phone_costs = _balance(company, start, end, pk=phone_account.pk) if phone_account else ZERO
    phone = money(max(phone_costs, ZERO) * row.phone_private_percent / 100)
    calc = PrivateUseCalculation(
        row=row,
        car_costs=car_costs,
        car_percent=percent,
        car_addition_full=full,
        car_addition=addition,
        car_vat_rate=vat_rate,
        car_vat=car_vat,
        phone_costs=phone_costs,
        phone=phone,
        charges_vat=charges_vat,
        logs=logs,
        vat_from_log=vat_from_log,
    )
    if full > addition:
        calc.notes.append(
            "The addition is capped at the car costs booked this year "
            f"({money(car_costs)}): it can never be more than the costs."
        )
    if has_car and not row.car_over_500_km:
        calc.notes.append(
            "No private-use addition: keep a complete trip log as proof that the car was driven "
            "at most 500 km privately."
        )
        if vat_due and not vat_from_log:
            calc.notes.append(
                "VAT is still due on the private kilometres, and commuting counts as private for "
                "VAT. Tick VAT by the kilometres in the trip log to work it out."
            )
        if log and not log.proves_no_addition:
            calc.notes.append(
                f"The trip log of {log.car} does not prove this: "
                + (
                    f"it comes to {log.yearly_private} private km a year."
                    if log.complete
                    else "it has gaps or readings that contradict each other."
                )
            )
    if row.car_vat_by_log and not vat_from_log:
        calc.notes.append(
            "VAT by the trip log needs one business vehicle with a complete log in the mileage "
            "log. Until then the flat percentage of the list price is used."
        )
    return calc


def book_private_use(row: PrivateUse, user: User | None = None) -> JournalEntry:
    """Book the year's private use correction on the last day of the year.

    Args:
        row: The inputs.
        user: Who books it.

    Returns:
        The posted entry: private withdrawals to 4590 private use corrections
        and, for the car's VAT, to VAT payable in box 1d.

    Raises:
        PostingError: If it is booked already, there is nothing to book, or
            the year is closed.
    """
    if row.entry_id:
        raise PostingError("The private use is booked. Undo it first to book a new amount.")
    calc = calculate_private_use(row)
    if calc.total <= 0:
        raise PostingError("There is no private use to book for this year.")
    company = row.company
    _, end = year_bounds(company, row.year)
    lines = [Line(system_account(company, "private_withdrawals"), debit=calc.total)]
    if calc.cost_correction:
        lines.append(
            Line(
                system_account(company, "private_use"),
                credit=calc.cost_correction,
                description="Car addition, phone and other private use",
            )
        )
    if calc.car_vat:
        lines.append(
            Line(
                system_account(company, "vat_high"),
                credit=calc.car_vat,
                description="VAT on private use of the car",
                vat_code=VatCode.PRIVATE_USE,
            )
        )
    with transaction.atomic():
        entry = post_entry(
            company,
            end,
            f"Private use {row.year}",
            lines,
            source=JournalEntry.Source.OWNER,
            reference=f"PRIVUSE{row.year}",
            user=user,
        )
        row.entry = entry
        row.booked_amount = calc.total
        row.booked_at, row.booked_by = timezone.now(), user
        row.save(update_fields=["entry", "booked_amount", "booked_at", "booked_by"])
        audit.record("private_use.book", obj=row, summary=f"Booked {row}: {calc.total}")
    return entry


def undo_private_use(row: PrivateUse, user: User | None = None) -> None:
    """Reverse the booked private use so the inputs can change.

    Args:
        row: Booked inputs.
        user: Who undoes it.

    Raises:
        PostingError: If nothing is booked or the year is closed.
    """
    entry = row.entry
    if entry is None:
        raise PostingError("Nothing is booked yet.")
    with transaction.atomic():
        row.entry, row.booked_amount, row.booked_at, row.booked_by = None, None, None, None
        row.save(update_fields=["entry", "booked_amount", "booked_at", "booked_by"])
        reverse_entry(entry, user=user, description=f"Undo {row}")
        audit.record("private_use.undo", obj=row, summary=f"Undid the booking of {row}")
