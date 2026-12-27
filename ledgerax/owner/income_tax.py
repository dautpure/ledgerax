"""The owner's income tax (IB) estimate for one year.

The steps follow the income tax return for an entrepreneur:

1. **Profit** from the ledger (revenue minus costs, after depreciation and
   the private use correction), the owner's share of it, plus costs that are
   not deductible and other corrections;
2. less the **small investment deduction** (KIA) from the fixed asset register;
3. less the **entrepreneur's deduction** (ondernemersaftrek): the
   self-employed deduction (zelfstandigenaftrek) and for starters the
   starter's deduction (startersaftrek), both only when the hours criterion
   is met. Except for starters, the self-employed deduction is at most the
   profit;
4. less the **SME profit exemption** (MKB-winstvrijstelling), a percentage
   of what is left (also of a loss);
5. the **taxable profit** joins wages and other box 1 income, less personal
   deductions, and is taxed in the **box 1 brackets**. Deductions that come off income
   in the top bracket count at a lower maximum rate, so the difference is
   added back (tariefsaanpassing);
6. less the **general tax credit**, which follows the taxable income, and the
   **labour tax credit**, which follows the labour income: the profit *before*
   the entrepreneur's deduction and the SME profit exemption, plus wages and
   income from other work;
7. plus the **income-related Zvw contribution** on the profit, up to the maximum;
8. less wage tax withheld and the provisional assessment already paid.

It is an estimate: it leaves out the tax partner, box 2 and 3, and credits
that depend on personal circumstances. Ledgerax prepares the figures; the
owner or the adviser files the return.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce

from ledgerax.books.models import JournalEntry, JournalLine
from ledgerax.books.year_end import net_result, year_bounds
from ledgerax.core.money import ZERO, money
from ledgerax.fixedassets.services import kia
from ledgerax.owner.hours import HoursProgress, progress
from ledgerax.owner.models import IncomeTaxYear
from ledgerax.owner.rates import Bracket, YearRates, rates_for
from ledgerax.tenancy.models import Company

ONE = Decimal(1)


def whole(amount: Decimal) -> Decimal:
    """Round down to whole euros, as the return does.

    Args:
        amount: An amount.

    Returns:
        The amount without cents, towards zero.
    """
    return amount.quantize(ONE, rounding=ROUND_DOWN)


def private_totals(company: Company, start: dt.date, end: dt.date) -> tuple[Decimal, Decimal]:
    """Private withdrawals and deposits booked in a period (closing entries left out).

    Args:
        company: The business.
        start: First day.
        end: Last day.

    Returns:
        ``(withdrawals, deposits)``, both positive.
    """
    out = []
    for key, debit_side in (("private_withdrawals", True), ("private_deposits", False)):
        agg = (
            JournalLine.objects.filter(
                entry__company=company,
                entry__date__gte=start,
                entry__date__lte=end,
                ledger_account__system_key=key,
            )
            .exclude(entry__source=JournalEntry.Source.CLOSING)
            .aggregate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
        )
        out.append(agg["d"] - agg["c"] if debit_side else agg["c"] - agg["d"])
    return out[0], out[1]


def new_estimate(company: Company, year: int) -> IncomeTaxYear:
    """Inputs for a year nobody filled in yet, not saved.

    Args:
        company: The business.
        year: Calendar year.

    Returns:
        The inputs; the owner and profit share come from an earlier year, else
        the company's first owner.
    """
    from ledgerax.tenancy.models import Membership

    earlier = IncomeTaxYear.objects.filter(company=company, year__lt=year).first()
    owner = (
        earlier.owner_id
        if earlier
        else Membership.objects.filter(company=company, role=Membership.Role.OWNER)
        .order_by("id")
        .values_list("user_id", flat=True)
        .first()
    )
    return IncomeTaxYear(
        account_id=company.account_id,
        company=company,
        year=year,
        owner_id=owner,
        profit_share=earlier.profit_share if earlier else Decimal(100),
    )


def estimate_for(company: Company, year: int) -> IncomeTaxYear:
    """Return the stored inputs for a year, creating an empty row on first use.

    Args:
        company: The business.
        year: Calendar year.

    Returns:
        The inputs; the owner defaults to the company's first owner.
    """
    row = IncomeTaxYear.objects.filter(company=company, year=year).first()
    if row is None:
        row = new_estimate(company, year)
        row.save()
    return row


@dataclass
class IncomeTaxCalculation:
    """The worked-out estimate.

    Attributes:
        inputs: The stored inputs.
        rates: Figures used.
        rates_known: False when the year's figures are not in Ledgerax yet.
        profit: Commercial profit of the business from the ledger.
        kia: Small investment deduction (the owner's share).
        hours: Hours criterion progress.
        withdrawals: Private withdrawals in the year.
        deposits: Private deposits in the year.
        notes: Warnings shown with the figures.
    """

    inputs: IncomeTaxYear
    rates: YearRates
    rates_known: bool
    profit: Decimal
    kia: Decimal
    hours: HoursProgress
    withdrawals: Decimal = ZERO
    deposits: Decimal = ZERO
    notes: list[str] = field(default_factory=list)

    @property
    def share(self) -> Decimal:
        """The owner's share as a fraction."""
        return self.inputs.profit_share / 100

    @property
    def own_profit(self) -> Decimal:
        """The owner's share of the commercial profit."""
        return money(self.profit * self.share)

    @property
    def fiscal_profit(self) -> Decimal:
        """Profit after the tax corrections, before KIA."""
        e = self.inputs
        return self.own_profit + e.non_deductible + e.other_adjustments

    @property
    def profit_after_kia(self) -> Decimal:
        """Profit from business (winst uit onderneming) after the KIA."""
        return self.fiscal_profit - self.kia

    @property
    def hours_met(self) -> bool:
        """True when the hours criterion is met."""
        return self.hours.met

    @property
    def self_employed(self) -> Decimal:
        """Self-employed deduction (zelfstandigenaftrek)."""
        if not self.hours_met:
            return ZERO
        if self.inputs.starter:
            return self.rates.self_employed
        return min(self.rates.self_employed, max(self.profit_after_kia, ZERO))

    @property
    def starter_deduction(self) -> Decimal:
        """Starter's deduction (startersaftrek)."""
        return self.rates.starter if self.hours_met and self.inputs.starter else ZERO

    @property
    def entrepreneur_deduction(self) -> Decimal:
        """Entrepreneur's deduction (ondernemersaftrek) in total."""
        return self.self_employed + self.starter_deduction

    @property
    def after_deduction(self) -> Decimal:
        """Profit after the entrepreneur's deduction."""
        return self.profit_after_kia - self.entrepreneur_deduction

    @property
    def sme_exemption(self) -> Decimal:
        """SME profit exemption (MKB-winstvrijstelling), negative on a loss."""
        return money(self.after_deduction * self.rates.sme_exemption)

    @property
    def taxable_profit(self) -> Decimal:
        """Taxable profit (belastbare winst uit onderneming)."""
        return self.after_deduction - self.sme_exemption

    @property
    def box1_income(self) -> Decimal:
        """Taxable income from work and home, whole euros."""
        e = self.inputs
        return whole(self.taxable_profit + e.wages + e.other_income - e.personal_deductions)

    @property
    def brackets(self) -> list[tuple[Bracket, Decimal, Decimal]]:
        """Tax per bracket."""
        return self.rates.box1_tax(max(self.box1_income, ZERO))

    @property
    def box1_tax(self) -> Decimal:
        """Box 1 tax and premiums from the brackets, before the cap on deductions and credits."""
        return sum((t for _, _, t in self.brackets), ZERO)

    @property
    def capped_deductions(self) -> Decimal:
        """Deductions that never count at the top rate (grondslagverminderende posten).

        The entrepreneur's deduction, the SME profit exemption (not on a loss)
        and the personal deductions. The KIA is part of the profit and is not
        capped.
        """
        return (
            self.entrepreneur_deduction
            + max(self.sme_exemption, ZERO)
            + self.inputs.personal_deductions
        )

    @property
    def deductions_in_top(self) -> Decimal:
        """The part of the deductions that comes off income in the top bracket."""
        return self.rates.deduction_cap(self.box1_income, self.capped_deductions)[0]

    @property
    def deduction_cap_tax(self) -> Decimal:
        """Extra tax because deductions count at a maximum rate (tariefsaanpassing)."""
        return self.rates.deduction_cap(self.box1_income, self.capped_deductions)[1]

    @property
    def tax_before_credits(self) -> Decimal:
        """Box 1 tax with the cap on deductions, before credits."""
        return self.box1_tax + self.deduction_cap_tax

    @property
    def general_credit(self) -> Decimal:
        """General tax credit (algemene heffingskorting)."""
        return self.rates.general_tax_credit(max(self.box1_income, ZERO))

    @property
    def labour_income(self) -> Decimal:
        """Labour income (arbeidsinkomen), the base of the labour tax credit.

        The profit counts before the entrepreneur's deduction and the SME
        profit exemption (article 8.1 Wet IB 2001), together with wages and
        income from other work.
        """
        return self.profit_after_kia + self.inputs.wages + self.inputs.other_income

    @property
    def labour_credit(self) -> Decimal:
        """Labour tax credit (arbeidskorting) on the labour income."""
        return self.rates.labour_tax_credit(self.labour_income)

    @property
    def credits_used(self) -> Decimal:
        """Tax credits taken off, never more than the tax."""
        return min(self.general_credit + self.labour_credit, self.tax_before_credits)

    @property
    def income_tax(self) -> Decimal:
        """Income tax after credits."""
        return self.tax_before_credits - self.credits_used

    @property
    def zvw_base(self) -> Decimal:
        """Income the Zvw is charged on: the profit, up to what wages leave of the maximum."""
        room = max(self.rates.zvw_max - self.inputs.wages, ZERO)
        return whole(min(max(self.taxable_profit + self.inputs.other_income, ZERO), room))

    @property
    def zvw(self) -> Decimal:
        """Income-related Zvw contribution."""
        return money(self.zvw_base * self.rates.zvw_rate)

    @property
    def total(self) -> Decimal:
        """Income tax plus Zvw for the year."""
        return self.income_tax + self.zvw

    @property
    def to_pay(self) -> Decimal:
        """Still to pay after wage tax and the provisional assessment (negative = refund)."""
        e = self.inputs
        return self.total - e.wage_tax_withheld - e.provisional_paid

    @property
    def monthly_reserve(self) -> Decimal:
        """Income tax and Zvw per month, to put aside or to ask as provisional assessment."""
        return money(self.total / 12)


def calculate(inputs: IncomeTaxYear, today: dt.date | None = None) -> IncomeTaxCalculation:
    """Work out the income tax estimate for a year.

    Args:
        inputs: Stored inputs.
        today: Reference date for the hours pace (defaults to today).

    Returns:
        The calculation.
    """
    company = inputs.company
    rates, known = rates_for(inputs.year)
    start, end = year_bounds(company, inputs.year)
    deduction = kia(company, inputs.year)
    hours = progress(
        company,
        inputs.owner_id,
        inputs.year,
        today=today,
        job_hours=inputs.job_hours,
        starter=inputs.starter,
    )
    withdrawals, deposits = private_totals(company, start, end)
    calc = IncomeTaxCalculation(
        inputs=inputs,
        rates=rates,
        rates_known=known,
        profit=net_result(company, start, end),
        kia=money(deduction.deduction * inputs.profit_share / 100),
        hours=hours,
        withdrawals=withdrawals,
        deposits=deposits,
    )
    if not known:
        calc.notes.append(
            f"The income tax figures for {inputs.year} are not in Ledgerax yet; the latest "
            "known ones are used."
        )
    if not deduction.known and deduction.deduction:
        calc.notes.append(f"The KIA amounts for {inputs.year} are not known yet.")
    if not calc.hours_met:
        calc.notes.append(
            "The hours criterion is not met (yet), so the self-employed and starter's "
            "deductions are left out. The SME profit exemption still applies."
        )
    if company.fiscal_year_start_month not in (None, 1):
        calc.notes.append(
            "The financial year does not follow the calendar year; income tax always does."
        )
    return calc
