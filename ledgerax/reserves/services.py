"""How much tax money a company should have put aside, and how much it has.

The **target** is everything the company already owes or is building up:

* all unpaid VAT: the running quarter, earlier quarters not finalised yet,
  finalised returns and suppleties not paid yet, and one-stop-shop VAT. A
  refund never lowers it, because it is not money in the bank yet;
* the income tax and Zvw estimate (eenmanszaak, VOF) or the Vpb estimate (BV)
  for this financial year and the last one, less what was paid already.

The **reserved** amount is what people marked as put aside. Ledgerax never
moves money. The free cash on the dashboard only counts money as gone from the
bank once the books show it (:attr:`Reserve.moved`), so marking a transfer
that was never made can't make the free cash look better.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.urls import reverse

from ledgerax.bank.csv_import import normalise_iban
from ledgerax.bank.models import BankAccount, BankTransaction
from ledgerax.books import vat_correction
from ledgerax.books.models import JournalEntry, VatCorrection, VatPeriod
from ledgerax.books.reports import balance, balance_of, vat_summary
from ledgerax.books.year_end import year_bounds, year_of
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.corporate import vpb
from ledgerax.corporate.models import VpbEstimate
from ledgerax.modules.rules import CORPORATE, INCOME_TAX
from ledgerax.owner import income_tax
from ledgerax.owner.models import IncomeTaxYear
from ledgerax.reserves.models import ReserveMove, ReserveSetting
from ledgerax.sales.payment_qr import MAX_AMOUNT, PaymentQr, epc_qr, is_valid_iban
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User


class ReserveError(ValueError):
    """An amount can't be put aside or taken back."""


@dataclass(frozen=True)
class Part:
    """One amount in the target.

    Attributes:
        kind: ``vat`` or ``tax``.
        label: What it is, e.g. "VAT Q4 2026".
        short: The same for a payment description, e.g. "Q4 2026".
        amount: How much, always above zero.
        url: Screen where the amount comes from.
        hint: Extra explanation, if any.
    """

    kind: str
    label: str
    short: str
    amount: Decimal
    url: str
    hint: str = ""


@dataclass(frozen=True)
class Reserve:
    """Target and progress of a company's tax reserve.

    Attributes:
        parts: What the target is made of.
        reserved: What was marked as put aside, less what was taken back.
        moved: Part of the reserve that has left the bank account according to
            the books: on the savings account, not in the bank balance.
        setting: Where the money is kept, or None while nobody chose.
        tax_name: "IB/Zvw" or "Vpb"; empty for a company without either.
    """

    parts: tuple[Part, ...]
    reserved: Decimal
    moved: Decimal
    setting: ReserveSetting | None
    tax_name: str

    def _sum(self, kind: str) -> Decimal:
        """Add up the parts of one kind.

        Args:
            kind: ``vat`` or ``tax``.

        Returns:
            The sum.
        """
        return sum((p.amount for p in self.parts if p.kind == kind), ZERO)

    @property
    def vat(self) -> Decimal:
        """Unpaid VAT."""
        return self._sum("vat")

    @property
    def tax(self) -> Decimal:
        """Income tax and Zvw, or Vpb, still to pay."""
        return self._sum("tax")

    @property
    def target(self) -> Decimal:
        """What should be put aside in total."""
        return self.vat + self.tax

    @property
    def to_transfer(self) -> Decimal:
        """What still has to be put aside."""
        return max(self.target - self.reserved, ZERO)

    @property
    def surplus(self) -> Decimal:
        """What is put aside above the target, e.g. after paying the VAT."""
        return max(self.reserved - self.target, ZERO)

    @property
    def on_track(self) -> bool:
        """True when enough is put aside."""
        return self.reserved >= self.target

    @property
    def percent(self) -> int:
        """Share of the target that is put aside, 0 to 100."""
        if self.on_track:
            return 100
        return max(0, int(100 * self.reserved / self.target))

    @property
    def covered(self) -> Decimal:
        """Part of the target that is already out of the bank balance."""
        return min(self.moved, self.target)

    @property
    def description(self) -> str:
        """Payment description, e.g. ``Reserve VAT Q4 2026 + IB 2026``."""
        groups = []
        quarters = ", ".join(p.short for p in self.parts if p.kind == "vat")
        if quarters:
            groups.append(f"VAT {quarters}")
        years = ", ".join(p.short for p in self.parts if p.kind == "tax")
        if years:
            groups.append(f"{self.tax_name.split('/')[0]} {years}")
        return f"Reserve {' + '.join(groups)}"[:140] if groups else "Tax reserve"


# --- The target --------------------------------------------------------------


def _vat_parts(company: Company, today: dt.date) -> list[Part]:
    """All VAT that is not paid yet.

    Args:
        company: The company.
        today: Reference date.

    Returns:
        One part per open quarter, plus finalised returns, suppleties and
        one-stop-shop VAT. Refunds are left out.
    """
    out: list[Part] = []
    corrections = reverse("books:vat_corrections")
    finalised = -balance(company, "vat_settlement")
    if finalised > 0:
        out.append(
            Part(
                "vat",
                "VAT returns finalised, not paid yet",
                "filed returns",
                finalised,
                reverse("books:vat_returns"),
                "Account 1530. Link the payment on the bank screen once you paid.",
            )
        )
    for case in vat_correction.open_cases(company):
        if case.route == VatCorrection.Route.SUPPLETIE and case.net > 0:
            out.append(
                Part(
                    "vat", f"Suppletie {case.period}", f"supp. {case.period}", case.net, corrections
                )
            )
    periods = VatPeriod.objects.filter(company=company, status=VatPeriod.Status.OPEN)
    for period in periods.order_by("year", "quarter"):
        amount = vat_summary(period)[1]
        if amount > 0:
            url = reverse("books:vat_period", args=[period.year, period.quarter])
            hint = "So far this quarter." if period.start <= today <= period.end else ""
            out.append(Part("vat", f"VAT {period}", str(period), amount, url, hint))
    oss = -balance(company, "vat_oss")
    if oss > 0:
        out.append(
            Part("vat", "VAT for other EU countries (OSS)", "OSS", oss, reverse("vatschemes:oss"))
        )
    return out


def _has_postings(company: Company, year: int) -> bool:
    """Whether anything was booked in a financial year.

    Args:
        company: The company.
        year: Start year.

    Returns:
        True when there is at least one posting.
    """
    start, end = year_bounds(company, year)
    return JournalEntry.objects.filter(company=company, date__gte=start, date__lte=end).exists()


def _income_tax(company: Company, year: int, today: dt.date) -> Decimal:
    """Income tax and Zvw still to pay for a year, from the estimate.

    Args:
        company: An eenmanszaak or VOF.
        year: Calendar year.
        today: Reference date.

    Returns:
        The amount; negative for a refund.
    """
    row = IncomeTaxYear.objects.filter(company=company, year=year).first()
    return income_tax.calculate(row or income_tax.new_estimate(company, year), today).to_pay


def _vpb(company: Company, year: int) -> Decimal:
    """Vpb still to pay for a year, from the estimate.

    Args:
        company: A BV.
        year: Start year of the financial year.

    Returns:
        The amount. Zero for a member of a fiscal unity: the parent pays. Once
        the Vpb was booked, never more than what is open on account 1800.
    """
    row = VpbEstimate.objects.filter(company=company, year=year).first() or VpbEstimate(
        account_id=company.account_id, company=company, year=year
    )
    calc = vpb.calculate(row)
    if calc.parent_unity:
        return ZERO
    if row.provision_entry_id:
        return min(calc.to_pay, max(-balance(company, "vpb_payable"), ZERO))
    return calc.to_pay


def _tax_parts(company: Company, today: dt.date) -> list[Part]:
    """Income tax and Zvw, or Vpb, of last year and this year.

    Args:
        company: The company.
        today: Reference date.

    Returns:
        The parts; empty for a legal form without profit tax.
    """
    owner = company.legal_form in INCOME_TAX
    if not owner and company.legal_form not in CORPORATE:
        return []
    this_year = today.year if owner else year_of(company, today)
    out = []
    for year in (this_year - 1, this_year):
        if not _has_postings(company, year):
            continue
        amount = _income_tax(company, year, today) if owner else _vpb(company, year)
        if amount <= 0:
            continue
        url = (
            reverse("owner:income_tax_year", args=[year])
            if owner
            else reverse("corporate:vpb_year", args=[year])
        )
        hint = (
            "On the profit so far."
            if year == this_year
            else "Paid it already? Enter that in the estimate."
        )
        label = f"{'Income tax and Zvw' if owner else 'Corporate tax (Vpb)'} {year}"
        out.append(Part("tax", label, str(year), amount, url, hint))
    return out


def tax_name(company: Company) -> str:
    """Short name of the company's profit tax.

    Args:
        company: The company.

    Returns:
        "IB/Zvw", "Vpb" or an empty text.
    """
    if company.legal_form in INCOME_TAX:
        return "IB/Zvw"
    return "Vpb" if company.legal_form in CORPORATE else ""


# --- What is put aside -------------------------------------------------------


def reserved_amount(company: Company) -> Decimal:
    """What was marked as put aside, less what was taken back.

    Args:
        company: The company.

    Returns:
        The sum of the moves.
    """
    total: Decimal = ReserveMove.objects.filter(company=company).aggregate(
        t=Coalesce(Sum("amount"), ZERO)
    )["t"]
    return total


def in_books(company: Company, setting: ReserveSetting | None) -> Decimal:
    """What the books show on the savings account, outside the bank balance.

    A savings account that is also in Ledgerax counts with its ledger balance.
    Otherwise the linked bank lines to and from its IBAN count: only those
    have lowered the bank balance.

    Args:
        company: The company.
        setting: Where the money is kept.

    Returns:
        The amount, never negative; zero for a virtual pot.
    """
    if setting is None or setting.kind == ReserveSetting.Kind.POT or not setting.iban:
        return ZERO
    for own in BankAccount.objects.filter(company=company).select_related("ledger_account"):
        if normalise_iban(own.iban) == setting.iban:
            if own.ledger_account.system_key == "bank":
                return ZERO  # booked on the same account as the bank balance
            # Arrived here, but still in the bank balance until that side is linked.
            waiting = max(-balance(company, "transit"), ZERO)
            return max(balance_of(own.ledger_account) - waiting, ZERO)
    lines = BankTransaction.objects.filter(
        company=company,
        counterparty_iban=setting.iban,
        status=BankTransaction.Status.MATCHED,
        bank_account__ledger_account__system_key="bank",
    )
    total: Decimal = lines.aggregate(t=Coalesce(Sum("amount"), ZERO))["t"]
    return max(-total, ZERO)


def suggested_setting(company: Company) -> ReserveSetting:
    """A new setting, filled with the company's savings account if it has one.

    Args:
        company: The company.

    Returns:
        The setting, not saved.
    """
    savings = (
        BankAccount.objects.filter(company=company)
        .exclude(iban="")
        .exclude(ledger_account__system_key="bank")
        .order_by("id")
        .first()
    )
    return ReserveSetting(
        account_id=company.account_id,
        company=company,
        iban=normalise_iban(savings.iban) if savings else "",
    )


def reserve_for(company: Company, today: dt.date | None = None) -> Reserve:
    """The tax reserve of a company.

    Args:
        company: The company.
        today: Reference date (defaults to today).

    Returns:
        Target, parts and what is put aside.
    """
    today = today or dt.date.today()
    setting = ReserveSetting.objects.filter(company=company).first()
    return Reserve(
        parts=tuple(_vat_parts(company, today) + _tax_parts(company, today)),
        reserved=reserved_amount(company),
        moved=in_books(company, setting),
        setting=setting,
        tax_name=tax_name(company),
    )


def transfer_code(reserve: Reserve, amount: Decimal) -> PaymentQr | None:
    """QR code that fills in the transfer to the savings account in a bank app.

    Args:
        reserve: The reserve.
        amount: What to transfer.

    Returns:
        The code, or None for a pot, an invalid IBAN or nothing to transfer.
    """
    s = reserve.setting
    if s is None or s.kind != ReserveSetting.Kind.ACCOUNT or not is_valid_iban(s.iban):
        return None
    if not 0 < amount <= MAX_AMOUNT:
        return None
    return epc_qr(s.holder or s.company.name, s.iban, amount, reserve.description)


def record_move(
    company: Company,
    amount: Decimal,
    description: str,
    user: User | None,
    *,
    seen: Decimal | None = None,
    today: dt.date | None = None,
) -> ReserveMove:
    """Record money put aside, or taken back to pay the tax.

    Args:
        company: The company.
        amount: Positive to put aside, negative to take back.
        description: What it was for.
        user: Who.
        seen: The reserved amount on the screen the person clicked on; a
            second click, or a colleague's, is refused.
        today: Date to record.

    Returns:
        The move.

    Raises:
        ReserveError: For a zero amount, more taken back than there is, or a
            reserve that changed in the meantime.
    """
    if not amount:
        raise ReserveError("Enter an amount.")
    with transaction.atomic():
        Company.objects.select_for_update().get(pk=company.pk)
        now = reserved_amount(company)
        if seen is not None and seen != now:
            raise ReserveError(
                "The reserve changed since you opened this page. Look at the amount again."
            )
        if now + amount < 0:
            raise ReserveError("You can't take back more than is put aside.")
        move = ReserveMove.objects.create(
            account_id=company.account_id,
            company=company,
            date=today or dt.date.today(),
            amount=amount,
            description=description[:140],
            created_by=user,
        )
        verb = "Put aside" if amount > 0 else "Took back"
        audit.record("reserve.move", obj=move, summary=f"{verb} {abs(amount)} for tax")
    return move
