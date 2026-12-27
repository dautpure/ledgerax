"""The management fee between group companies: calculation, monthly invoices and yearly review.

The provider (usually the holding) employs the director and pays the salary;
the client (the operating BV) pays a monthly fee. The fee should at least
cover what the director costs the provider, plus a margin, and should not be
more than an independent manager would charge (arm's length, art. 8b Wet Vpb).

Within one VAT unity (fiscale eenheid btw) the fee is outside the scope of
VAT; otherwise the provider charges 21%.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce

from ledgerax.books.chart import system_account
from ledgerax.books.tax import default_tax_rate
from ledgerax.books.vat import VatCode
from ledgerax.books.vat_return import unity_of
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money
from ledgerax.crm.models import Contact
from ledgerax.payroll.calc import calculate
from ledgerax.payroll.models import (
    FeeReview,
    ManagementAgreement,
    ManagementFeeCharge,
    PayRun,
    Payslip,
)
from ledgerax.payroll.services import month_end, profile_for
from ledgerax.purchases.models import Bill, BillLine
from ledgerax.purchases.services import recalculate as recalculate_bill
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import recalculate as recalculate_invoice
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Weeks a full-time director works in a year (52 less holidays and public holidays).
WORK_WEEKS = Decimal(46)

#: Margins usually seen for management services between group companies.
TYPICAL_MARGIN = (Decimal(5), Decimal(15))


def same_vat_unity(a: Company, b: Company) -> bool:
    """Whether two companies file VAT together (fiscale eenheid btw).

    Args:
        a: One company.
        b: The other.

    Returns:
        True when both are in the same VAT unity.
    """
    ua = unity_of(a)
    return ua is not None and ua == unity_of(b)


@dataclass
class Cost:
    """What the director costs the provider in a year.

    Attributes:
        salary: Gross salary and one-off pay.
        holiday: Holiday allowance earned.
        premiums: Employer premiums and the Zvw levy.
        pension: Employer pension contribution.
        allowances: Tax-free allowances and WKR perks.
        other: Other yearly costs from the agreement.
        actual: True when taken from booked payslips, False when projected.
    """

    salary: Decimal = ZERO
    holiday: Decimal = ZERO
    premiums: Decimal = ZERO
    pension: Decimal = ZERO
    allowances: Decimal = ZERO
    other: Decimal = ZERO
    actual: bool = False

    @property
    def payroll(self) -> Decimal:
        """Payroll cost without the other costs."""
        return self.salary + self.holiday + self.premiums + self.pension + self.allowances

    @property
    def total(self) -> Decimal:
        """Everything."""
        return self.payroll + self.other

    def add(self, slip: Payslip) -> None:
        """Add one payslip.

        Args:
            slip: The payslip.
        """
        self.salary += slip.salary + slip.bonus
        self.holiday += slip.holiday_accrual
        self.premiums += slip.employer_premiums
        self.pension += slip.pension_employer
        self.allowances += slip.tax_free_total + slip.travel_taxed


def projected_cost(agreement: ManagementAgreement, year: int) -> Cost:
    """The director's cost for a full year, from the contract figures.

    Simulates the twelve payslips (nothing is saved).

    Args:
        agreement: The agreement.
        year: Calendar year.

    Returns:
        The cost; only ``other`` when no director is linked.
    """
    cost = Cost(other=agreement.other_costs)
    director = agreement.director
    if director is None:
        return cost
    profile = profile_for(agreement.company)
    # Steady state: the allowance earned after last year's payout month is
    # paid out this year.
    reserved = ZERO
    if not director.holiday_monthly:
        accrual = money(director.monthly_salary * director.holiday_pct / 100)
        reserved = accrual * (12 - profile.holiday_pay_month)
    ytd_zvw = ytd_sv = ZERO
    for month in range(1, 13):
        run = PayRun(
            company=agreement.company, year=year, month=month, pay_date=month_end(year, month)
        )
        slip = Payslip(
            run=run, employee=director, travel_km=director.travel_km, home_days=director.home_days
        )
        # A full-year projection: the director is employed every month.
        start, end = director.start_date, director.end_date
        director.start_date, director.end_date = dt.date(year, 1, 1), None
        try:
            calculate(
                slip,
                profile,
                holiday_reserved=reserved,
                ytd_zvw_wage=ytd_zvw,
                ytd_sv_wage=ytd_sv,
            )
        finally:
            director.start_date, director.end_date = start, end
        reserved += slip.holiday_accrual - slip.holiday_paid
        ytd_zvw += slip.zvw_wage
        ytd_sv += slip.sv_wage
        cost.add(slip)
    return cost


def actual_cost(agreement: ManagementAgreement, year: int) -> Cost:
    """The director's cost from the booked payslips of a year.

    Args:
        agreement: The agreement.
        year: Calendar year.

    Returns:
        The cost, with ``actual`` set.
    """
    cost = Cost(other=agreement.other_costs, actual=True)
    if agreement.director is None:
        return cost
    for slip in Payslip.objects.filter(
        employee=agreement.director, run__year=year, run__status=PayRun.Status.BOOKED
    ):
        cost.add(slip)
    return cost


@dataclass
class FeeCalculation:
    """The cost-plus calculation of the fee for a year.

    Attributes:
        agreement: The agreement.
        year: Calendar year.
        cost: The director's projected cost.
        margin_pct: Margin on top of the cost.
        margin: Margin amount.
        yearly_fee: Cost plus margin.
        suggested_monthly: Yearly fee divided by 12.
        monthly_fee: The fee the agreement charges per month now.
        hours: Hours per year under the agreement.
        hourly: Effective rate per hour of the suggested fee.
        vat_unity: Both companies are in one VAT unity.
    """

    agreement: ManagementAgreement
    year: int
    cost: Cost
    margin_pct: Decimal
    margin: Decimal
    yearly_fee: Decimal
    suggested_monthly: Decimal
    monthly_fee: Decimal
    hours: Decimal
    hourly: Decimal
    vat_unity: bool


def monthly_fee(agreement: ManagementAgreement, suggested: Decimal) -> Decimal:
    """The fee to invoice per month under the agreement's basis.

    Args:
        agreement: The agreement.
        suggested: The cost-plus monthly fee.

    Returns:
        Fixed fee, cost plus margin, or hours times rate (per month).
    """
    if agreement.fee_basis == ManagementAgreement.Basis.COST_PLUS:
        return suggested
    if agreement.fee_basis == ManagementAgreement.Basis.HOURLY:
        rate = agreement.hourly_rate or ZERO
        return money(rate * agreement.hours_per_week * WORK_WEEKS / 12)
    return agreement.monthly_fee


def calculation(agreement: ManagementAgreement, year: int) -> FeeCalculation:
    """Work out the cost-plus fee for a year.

    Args:
        agreement: The agreement.
        year: Calendar year.

    Returns:
        The calculation.
    """
    cost = projected_cost(agreement, year)
    margin = money(cost.total * agreement.markup_pct / 100)
    yearly = money(cost.total) + margin
    suggested = money(yearly / 12)
    hours = agreement.hours_per_week * WORK_WEEKS
    return FeeCalculation(
        agreement=agreement,
        year=year,
        cost=cost,
        margin_pct=agreement.markup_pct,
        margin=margin,
        yearly_fee=yearly,
        suggested_monthly=suggested,
        monthly_fee=monthly_fee(agreement, suggested),
        hours=hours,
        hourly=money(yearly / hours) if hours else ZERO,
        vat_unity=same_vat_unity(agreement.company, agreement.client),
    )


def _contact(owner: Company, other: Company, *, supplier: bool) -> Contact:
    """The customer or supplier in ``owner``'s books that stands for the group company ``other``.

    Args:
        owner: Whose contact list.
        other: The group company.
        supplier: Look for (or create) a supplier instead of a customer.

    Returns:
        The contact, created when missing.
    """
    qs = Contact.objects.filter(company=owner)
    found = (qs.filter(kvk_number=other.kvk_number) if other.kvk_number else qs.none()).first()
    found = found or qs.filter(name=other.name).first()
    if found is None:
        found = Contact.objects.create(
            account_id=owner.account_id,
            company=owner,
            name=other.name,
            kvk_number=other.kvk_number or "",
            is_customer=not supplier,
            is_supplier=supplier,
        )
    elif supplier and not found.is_supplier:
        found.is_supplier = True
        found.save(update_fields=["is_supplier"])
    elif not supplier and not found.is_customer:
        found.is_customer = True
        found.save(update_fields=["is_customer"])
    return found


def create_charge(
    agreement: ManagementAgreement, year: int, month: int, user: User | None = None
) -> ManagementFeeCharge:
    """Prepare one month's fee: a draft invoice in the provider and a draft bill in the client.

    Both stay drafts, so the figures can be checked before they are
    finalised (invoice) and approved (bill) on their own screens.

    Args:
        agreement: The agreement.
        year: Year.
        month: Month.
        user: Who prepares it.

    Returns:
        The charge.

    Raises:
        ValueError: If the month was already charged, the agreement doesn't
            run that month, or the fee is zero.
    """
    last = month_end(year, month)
    if not agreement.active_on(last) and not agreement.active_on(dt.date(year, month, 1)):
        raise ValueError("The agreement doesn't run in that month.")
    if ManagementFeeCharge.objects.filter(agreement=agreement, year=year, month=month).exists():
        raise ValueError(f"The fee for {month:02d}-{year} was already prepared.")
    amount = calculation(agreement, year).monthly_fee
    if amount <= 0:
        raise ValueError("The monthly fee is zero; set the fee in the agreement first.")
    provider, client = agreement.company, agreement.client
    unity = same_vat_unity(provider, client)
    period = f"{dt.date(year, month, 1):%B %Y}"
    text = f"Management services {period} (agreement of {agreement.start_date:%d-%m-%Y})"
    with system_setup(), transaction.atomic():
        invoice = Invoice.objects.create(
            account_id=provider.account_id,
            company=provider,
            contact=_contact(provider, client, supplier=False),
            issue_date=last,
            reference=f"Management fee {month:02d}-{year}",
        )
        InvoiceLine.objects.create(
            invoice=invoice,
            description=text,
            quantity=Decimal(1),
            unit_price=amount,
            tax_rate=default_tax_rate(
                provider, VatCode.SALES_UNITY if unity else VatCode.SALES_HIGH
            ),
            revenue_account=system_account(provider, "management_fee"),
        )
        recalculate_invoice(invoice)
        bill = Bill.objects.create(
            account_id=client.account_id,
            company=client,
            contact=_contact(client, provider, supplier=True),
            supplier_reference=f"Management fee {month:02d}-{year}",
            bill_date=last,
        )
        BillLine.objects.create(
            bill=bill,
            description=text,
            expense_account=system_account(client, "management_fee_expense"),
            tax_rate=default_tax_rate(
                client, VatCode.PURCHASE_NONE if unity else VatCode.PURCHASE_HIGH
            ),
            net_amount=amount,
        )
        recalculate_bill(bill)
        charge = ManagementFeeCharge.objects.create(
            account_id=provider.account_id,
            agreement=agreement,
            year=year,
            month=month,
            amount=amount,
            invoice=invoice,
            bill=bill,
        )
        audit.record(
            "payroll.fee_charge",
            obj=agreement,
            summary=f"Prepared management fee {month:02d}-{year}: {amount}",
        )
    return charge


def remove_charge(charge: ManagementFeeCharge) -> None:
    """Delete a prepared month while its invoice and bill are still drafts.

    Args:
        charge: The charge.

    Raises:
        ValueError: If the invoice was finalised or the bill approved.
    """
    inv, bill = charge.invoice, charge.bill
    if (inv and not inv.is_draft) or (bill and not bill.is_draft):
        raise ValueError(
            "The invoice is final or the bill approved; correct it with a credit note instead."
        )
    with system_setup(), transaction.atomic():
        charge.delete()
        if inv:
            inv.delete()
        if bill:
            bill.delete()


def charged(agreement: ManagementAgreement, year: int) -> Decimal:
    """Fees prepared for a year (excluding VAT).

    Args:
        agreement: The agreement.
        year: Calendar year.

    Returns:
        The total.
    """
    return ManagementFeeCharge.objects.filter(agreement=agreement, year=year).aggregate(
        t=Coalesce(Sum("amount"), ZERO)
    )["t"]


def review_for(agreement: ManagementAgreement, year: int) -> FeeReview:
    """The yearly review, created on first use.

    Args:
        agreement: The agreement.
        year: Calendar year.

    Returns:
        The review.
    """
    with system_setup():
        row, _ = FeeReview.objects.get_or_create(
            agreement=agreement, year=year, defaults={"account_id": agreement.account_id}
        )
    return row


@dataclass
class ReviewOutcome:
    """The figures behind the yearly arm's-length review.

    Attributes:
        review: The stored review.
        fee: Fees charged in the year (or projected when none were prepared).
        fee_projected: True when ``fee`` is a projection.
        cost: The director's cost (booked payslips, or projected).
        margin: Fee minus cost.
        margin_pct: Margin in percent of cost.
        hours: Hours per year under the agreement.
        hourly: Effective fee per hour.
        findings: Plain-language observations.
        ok: True when nothing needs attention.
    """

    review: FeeReview
    fee: Decimal
    fee_projected: bool
    cost: Cost
    margin: Decimal
    margin_pct: Decimal
    hours: Decimal
    hourly: Decimal
    findings: list[str]
    ok: bool


def evaluate_review(review: FeeReview) -> ReviewOutcome:
    """Compare the fee with the cost and the market rate.

    Args:
        review: The review of a year.

    Returns:
        The outcome.
    """
    agreement, year = review.agreement, review.year
    fee = charged(agreement, year)
    projected = fee == 0
    calc = calculation(agreement, year)
    if projected:
        fee = calc.monthly_fee * 12
    cost = actual_cost(agreement, year)
    if cost.payroll == 0:
        cost = calc.cost
    margin = fee - cost.total
    pct = money(margin / cost.total * 100) if cost.total else ZERO
    hours = calc.hours
    hourly = money(fee / hours) if hours else ZERO
    findings: list[str] = []
    ok = True
    if margin < 0:
        ok = False
        findings.append(
            "The fee does not cover what the director costs the provider. An independent "
            "company would not work at a loss; raise the fee or explain why."
        )
    elif pct < TYPICAL_MARGIN[0]:
        findings.append(
            f"The margin of {pct}% is below the {TYPICAL_MARGIN[0]}% to "
            f"{TYPICAL_MARGIN[1]}% usually seen; explain it in the conclusion."
        )
    elif pct > TYPICAL_MARGIN[1]:
        findings.append(
            f"The margin of {pct}% is above the usual {TYPICAL_MARGIN[1]}%; check the client "
            "would pay that to an independent manager."
        )
    else:
        findings.append(f"The margin of {pct}% is within the usual range.")
    if review.market_hourly_rate:
        if hourly > review.market_hourly_rate:
            ok = False
            findings.append(
                f"The fee works out at {hourly} per hour, above the market rate of "
                f"{review.market_hourly_rate}. The client pays more than it would pay an outsider."
            )
        else:
            findings.append(
                f"The fee works out at {hourly} per hour, at or below the market rate of "
                f"{review.market_hourly_rate}."
            )
    else:
        findings.append("Enter a market rate per hour to compare the fee with the market.")
    if not review.conclusion or not review.reviewed_on:
        ok = False
        findings.append("Write the conclusion and the review date to complete the review.")
    return ReviewOutcome(
        review=review,
        fee=fee,
        fee_projected=projected,
        cost=cost,
        margin=margin,
        margin_pct=pct,
        hours=hours,
        hourly=hourly,
        findings=findings,
        ok=ok,
    )
