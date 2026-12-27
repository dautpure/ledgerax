"""Employees, pay runs and payslips, the DGA salary check and the management fee."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, ClassVar

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from ledgerax.books.models import JournalEntry
from ledgerax.purchases.models import Bill
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company, TenantModel

ZERO = Decimal("0.00")


def _money(verbose_name: str | None = None, **kwargs: Any) -> models.DecimalField:
    """A money field: 18 digits, 2 decimals, default zero.

    Args:
        verbose_name: Label.
        **kwargs: Extra field options (help text).

    Returns:
        The field.
    """
    return models.DecimalField(
        verbose_name, max_digits=18, decimal_places=2, default=ZERO, **kwargs
    )


def _pct(verbose_name: str, default: str = "0.00", **kwargs: Any) -> models.DecimalField:
    """A percentage field such as 8.00.

    Args:
        verbose_name: Label.
        default: Default value.
        **kwargs: Extra field options.

    Returns:
        The field.
    """
    return models.DecimalField(
        verbose_name, max_digits=6, decimal_places=3, default=Decimal(default), **kwargs
    )


class PayrollProfile(TenantModel):
    """A company's payroll settings as an employer.

    Attributes:
        company: The employer.
        payroll_tax_number: Loonheffingennummer, e.g. 123456789L01.
        large_employer: True when the Belastingdienst classed the company as a
            large employer (higher Aof premium).
        whk_rate: The company's own Whk premium from the Belastingdienst's
            yearly notice; empty uses the average rate.
        holiday_pay_month: Month in which the reserved holiday allowance is paid.
        pay_day: Day of the month salaries are paid.
        km_rate: What the company pays its employees per kilometre. The part
            above the year's tax-free maximum is taxed as wage.
    """

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="payroll")
    payroll_tax_number = models.CharField(
        "Payroll tax number (loonheffingennummer)", max_length=12, blank=True
    )
    large_employer = models.BooleanField(
        "Large employer (higher disability premium)",
        default=False,
        help_text="Only when the Belastingdienst told you so; most companies are small employers.",
    )
    whk_rate = models.DecimalField(
        "Whk premium %",
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="From the Belastingdienst's yearly Whk notice (beschikking). "
        "Leave empty to use the average rate.",
    )
    holiday_pay_month = models.PositiveSmallIntegerField(
        "Holiday allowance paid in month", default=5
    )
    pay_day = models.PositiveSmallIntegerField("Salary paid on day", default=25)
    km_rate = models.DecimalField(
        "Travel allowance per km (€)",
        max_digits=4,
        decimal_places=2,
        default=Decimal("0.23"),
        db_default=Decimal("0.23"),
        validators=[
            MinValueValidator(Decimal(0)),
            MaxValueValidator(Decimal(1), "Enter euros per kilometre, for example 0.23."),
        ],
        help_text="What you pay employees per kilometre, in euros. For example 0.19 or 0.23.",
    )

    def __str__(self) -> str:
        """Return e.g. "Payroll Holding B.V."."""
        return f"Payroll {self.company}"


class Employee(TenantModel):
    """Someone on the company's payroll, including the director-shareholder (DGA).

    Attributes:
        company: The employer.
        number: Personnel number, unique per employer.
        name: Full name.
        address: Street and number.
        postal_code: Postcode.
        city: Place of residence.
        bsn: Citizen service number (burgerservicenummer), printed on the
            salary statement.
        birth_date: Date of birth; decides the state pension (AOW) rates.
        start_date: First working day.
        end_date: Last working day, if the employment ended.
        job_title: Position.
        is_director: Statutory director of the employer (bestuurder).
        is_dga: Director-shareholder with a substantial interest: not insured
            for unemployment and disability (no WW, WIA premiums) and subject
            to the customary salary rule.
        works_at: Group company the employee works for, e.g. the werk-BV
            that pays the holding a management fee.
        contract_type: Written permanent contract (low unemployment premium)
            or another contract (high premium).
        hours_per_week: Contract hours.
        monthly_salary: Gross monthly salary for full months.
        holiday_pct: Holiday allowance in percent of the salary.
        holiday_monthly: Pay the holiday allowance every month instead of
            reserving it until the holiday allowance month.
        apply_tax_credit: Apply the payroll tax credit (loonheffingskorting);
            only at one employer at a time.
        pension_employee_pct: Employee pension contribution in percent of the
            pension base (salary above the franchise).
        pension_employer_pct: Employer pension contribution in percent of the
            pension base.
        pension_franchise: Yearly part of the salary without pension build-up;
            empty uses the year's default.
        ruling_30: The employee has the 30% ruling for workers hired from abroad.
        ruling_end: Last day of the 30% ruling.
        car_list_price: List price of the company car, if one is available
            for private use.
        car_electric: The car has zero emissions (lower addition).
        car_contribution: What the employee pays per month for private use.
        travel_km: Commuting and business kilometres paid per month.
        home_days: Working-from-home days per month paid tax-free.
        iban: Bank account for the net salary.
        notes: Free text.
        created_at: When added.
    """

    class Contract(models.TextChoices):
        """Contract type for the unemployment premium."""

        PERMANENT = "permanent", "Written permanent contract (low WW premium)"
        FLEXIBLE = "flexible", "Fixed-term, on-call or no written contract (high WW premium)"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="employees")
    number = models.CharField("Personnel number", max_length=20)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=200, blank=True)
    postal_code = models.CharField(max_length=12, blank=True)
    city = models.CharField(max_length=100, blank=True)
    bsn = models.CharField("BSN", max_length=9, blank=True)
    birth_date = models.DateField("Date of birth", null=True, blank=True)
    start_date = models.DateField("Employed since")
    end_date = models.DateField("Employed until", null=True, blank=True)
    job_title = models.CharField(max_length=100, blank=True)
    is_director = models.BooleanField("Statutory director (bestuurder)", default=False)
    is_dga = models.BooleanField(
        "Director-shareholder (DGA) with 5% or more of the shares",
        default=False,
        help_text="Not insured for WW and WIA, so no unemployment or disability premiums; "
        "the customary salary rule applies.",
    )
    works_at = models.ForeignKey(
        Company,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="seconded_employees",
        verbose_name="Works for (group company)",
        help_text="E.g. the operating company that pays this company a management fee.",
    )
    contract_type = models.CharField(
        max_length=10, choices=Contract.choices, default=Contract.PERMANENT
    )
    hours_per_week = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("40.00"))
    monthly_salary = _money("Gross monthly salary")
    holiday_pct = _pct("Holiday allowance %", "8.00")
    holiday_monthly = models.BooleanField("Pay holiday allowance every month", default=False)
    apply_tax_credit = models.BooleanField(
        "Apply the payroll tax credit (loonheffingskorting)",
        default=True,
        help_text="Only at one employer at a time, usually the main job.",
    )
    pension_employee_pct = _pct("Employee pension contribution %")
    pension_employer_pct = _pct("Employer pension contribution %")
    pension_franchise = models.DecimalField(
        "Pension franchise per year",
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Leave empty for the year's standard amount.",
    )
    ruling_30 = models.BooleanField("30% ruling", default=False)
    ruling_end = models.DateField("30% ruling ends", null=True, blank=True)
    car_list_price = models.DecimalField(
        "Company car list price",
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Including VAT and BPM. Leave empty without a company car.",
    )
    car_electric = models.BooleanField("Zero-emission car", default=False)
    car_contribution = _money("Own contribution for the car per month")
    travel_km = models.DecimalField(
        "Kilometres paid per month", max_digits=8, decimal_places=1, default=Decimal(0)
    )
    home_days = models.PositiveSmallIntegerField("Working-from-home days per month", default=0)
    iban = models.CharField("IBAN", max_length=34, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["company", "name"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "number"], name="employee_unique_number"),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=models.F("start_date")),
                name="employee_end_after_start",
            ),
            models.CheckConstraint(condition=Q(monthly_salary__gte=0), name="employee_salary_0"),
        ]

    def __str__(self) -> str:
        """Return the name."""
        return self.name

    def employed_in(self, first: dt.date, last: dt.date) -> bool:
        """Whether the employment overlaps a period.

        Args:
            first: First day of the period.
            last: Last day of the period.

        Returns:
            True if the employee worked at least one day of it.
        """
        return self.start_date <= last and (self.end_date is None or self.end_date >= first)


class PayRun(TenantModel):
    """The payroll of one month: a payslip per employee, booked as one entry.

    Attributes:
        company: The employer.
        year: Calendar year.
        month: Month 1-12.
        pay_date: Date the salaries are paid; the booking date.
        status: Draft or booked.
        entry: The ledger booking.
        notes: Free text.
        created_at: When prepared.
        booked_at: When booked.
        booked_by: Who booked it.
    """

    class Status(models.TextChoices):
        """Lifecycle."""

        DRAFT = "draft", "Draft"
        BOOKED = "booked", "Booked"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="pay_runs")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    pay_date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    entry = models.OneToOneField(
        JournalEntry, null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    booked_at = models.DateTimeField(null=True, blank=True)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["company", "-year", "-month"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year", "month"], name="payrun_unique"),
            models.CheckConstraint(condition=Q(month__gte=1, month__lte=12), name="payrun_month"),
        ]

    def __str__(self) -> str:
        """Return e.g. "Payroll 03-2026"."""
        return f"Payroll {self.month:02d}-{self.year}"

    @property
    def is_booked(self) -> bool:
        """True once booked."""
        return self.status == self.Status.BOOKED

    @property
    def first_day(self) -> dt.date:
        """First day of the month."""
        return dt.date(self.year, self.month, 1)


#: Payslip figures the user may overwrite by hand (all others follow from them).
OVERRIDABLE = (
    "salary",
    "holiday_paid",
    "car_addition",
    "ruling_allowance",
    "pension_employee",
    "pension_employer",
    "wage_tax",
    "awf",
    "aof",
    "whk",
    "zvw",
)


class Payslip(TenantModel):
    """One employee's pay for one month. Amounts are per month.

    Inputs come from the employee and the run; the rest is calculated by
    :func:`ledgerax.payroll.calc.calculate`. A figure in ``overrides`` was
    typed in by the user and is kept on recalculation.

    Attributes:
        run: The pay run.
        employee: Who is paid.
        days_worked: Calendar days employed in the month.
        days_in_month: Calendar days of the month.
        salary: Gross salary (part of a month pro rata).
        bonus: Bonus or other one-off pay (taxed with the special rate).
        holiday_paid: Holiday allowance paid out this month.
        holiday_accrual: Holiday allowance earned this month (cost).
        car_addition: Taxable addition for private use of the company car,
            after the employee's own contribution.
        car_contribution: Own contribution for the car, deducted from net pay.
        ruling_allowance: Tax-free part under the 30% ruling.
        pension_employee: Employee pension contribution (deducted before tax).
        pension_employer: Employer pension contribution (cost).
        taxable_wage: Wage for wage tax (loon voor de loonbelasting/premie volksverzekeringen).
        sv_wage: Premium wage for the employee insurances, capped.
        zvw_wage: Wage for the Zvw levy, capped.
        wage_tax: Wage tax withheld (loonheffing), including on special pay.
        special_tax: The part of ``wage_tax`` on special pay.
        general_credit: General tax credit applied this month.
        labour_credit: Labour tax credit applied this month.
        awf: Employer unemployment premium.
        aof: Employer disability premium.
        whk: Employer return-to-work premium.
        zvw: Employer health insurance levy.
        travel_km: Kilometres paid this month.
        travel_rate: Company rate per kilometre used; zero on payslips made
            before the rate was a setting.
        travel_allowance: Tax-free travel allowance.
        travel_taxed: Travel allowance above the tax-free maximum, taxed as wage.
        home_days: Working-from-home days this month.
        home_allowance: Tax-free working-from-home allowance.
        other_allowance: Other tax-free cost reimbursements.
        wkr_perks: Perks paid under the work-related costs scheme (WKR).
        net_pay: Paid to the employee.
        insured: Insured for the employee insurances (False for a DGA or past AOW age).
        aow_age: The employee had reached state pension age.
        tax_credit: The payroll tax credit was applied.
        overrides: Figures typed in by the user, as text by field name.
        notes: Printed on the payslip.
    """

    run = models.ForeignKey(PayRun, on_delete=models.CASCADE, related_name="payslips")
    employee = models.ForeignKey(Employee, on_delete=models.RESTRICT, related_name="payslips")
    days_worked = models.PositiveSmallIntegerField(default=0)
    days_in_month = models.PositiveSmallIntegerField(default=0)
    salary = _money()
    bonus = _money("Bonus or one-off pay")
    holiday_paid = _money()
    holiday_accrual = _money()
    car_addition = _money()
    car_contribution = _money()
    ruling_allowance = _money()
    pension_employee = _money()
    pension_employer = _money()
    taxable_wage = _money()
    sv_wage = _money()
    zvw_wage = _money()
    wage_tax = _money()
    special_tax = _money()
    general_credit = _money()
    labour_credit = _money()
    awf = _money()
    aof = _money()
    whk = _money()
    zvw = _money()
    travel_km = models.DecimalField(
        "Kilometres paid", max_digits=8, decimal_places=1, default=Decimal(0)
    )
    travel_rate = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal(0), db_default=Decimal(0)
    )
    travel_allowance = _money()
    travel_taxed = _money(db_default=ZERO)
    home_days = models.PositiveSmallIntegerField("Working-from-home days", default=0)
    home_allowance = _money()
    other_allowance = _money("Other tax-free reimbursements")
    wkr_perks = _money("Perks under the WKR")
    net_pay = _money()
    insured = models.BooleanField(default=True)
    aow_age = models.BooleanField(default=False)
    tax_credit = models.BooleanField(default=True)
    overrides = models.JSONField(default=dict, blank=True)
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["run", "employee__name"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["run", "employee"], name="payslip_unique"),
        ]

    def __str__(self) -> str:
        """Return "run: employee"."""
        return f"{self.run}: {self.employee}"

    @property
    def tax_credits(self) -> Decimal:
        """General and labour tax credit taken into account this month."""
        return self.general_credit + self.labour_credit

    @property
    def gross_total(self) -> Decimal:
        """Salary, one-off pay, holiday allowance and taxed travel allowance paid."""
        return self.salary + self.bonus + self.holiday_paid + self.travel_taxed

    @property
    def tax_free_total(self) -> Decimal:
        """All tax-free allowances and WKR perks paid with the salary."""
        return self.travel_allowance + self.home_allowance + self.other_allowance + self.wkr_perks

    @property
    def employer_premiums(self) -> Decimal:
        """AWf, Aof, Whk and the Zvw levy."""
        return self.awf + self.aof + self.whk + self.zvw

    @property
    def employer_cost(self) -> Decimal:
        """Everything this month costs the employer."""
        return (
            self.salary
            + self.bonus
            + self.holiday_accrual
            + self.employer_premiums
            + self.pension_employer
            + self.travel_taxed
            + self.tax_free_total
        )


class SalaryCheck(TenantModel):
    """The customary salary (gebruikelijk loon) check of a DGA for one year.

    Attributes:
        employee: The DGA.
        year: Calendar year.
        comparable_salary: Salary in the most comparable job elsewhere, per year.
        comparable_description: Which job and where the figure comes from.
        lower_justified: The DGA can show the most comparable salary is lower
            than the norm amount, so that lower amount applies.
        justification: Why, in a few sentences.
        resolution_date: Date of the shareholders' resolution setting the salary.
        notes: Free text.
        updated_at: Last change.
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="salary_checks")
    year = models.PositiveSmallIntegerField()
    comparable_salary = models.DecimalField(
        "Most comparable salary per year",
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="What someone in a comparable job outside the company earns, "
        "including holiday allowance.",
    )
    comparable_description = models.TextField(
        "Where the comparable salary comes from",
        blank=True,
        help_text="E.g. a vacancy, a salary survey or a collective agreement scale.",
    )
    lower_justified = models.BooleanField(
        "The comparable salary is lower than the norm amount and I can show it", default=False
    )
    justification = models.TextField(blank=True)
    resolution_date = models.DateField("Shareholders' resolution on", null=True, blank=True)
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["employee", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["employee", "year"], name="salarycheck_unique"),
        ]

    def __str__(self) -> str:
        """Return e.g. "Customary salary 2026: Jan"."""
        return f"Customary salary {self.year}: {self.employee}"


class WkrYear(TenantModel):
    """The work-related costs scheme (werkkostenregeling) of a company for one year.

    Attributes:
        company: The employer.
        year: Calendar year.
        other_costs: WKR costs not paid through payroll, e.g. a Christmas
            gift bought on a company card.
        notes: Free text.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="wkr_years")
    year = models.PositiveSmallIntegerField()
    other_costs = _money(
        "Other WKR costs this year", help_text="Staff perks not paid through the payslips."
    )
    notes = models.TextField(blank=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "year"], name="wkryear_unique"),
        ]

    def __str__(self) -> str:
        """Return e.g. "WKR 2026"."""
        return f"WKR {self.year}"


class WkrBenefit(TenantModel):
    """A perk given to one employee outside the payslip, logged against the WKR.

    Perks in the free space (vrije ruimte) count towards the company's WKR
    budget; targeted exemptions (gerichte vrijstellingen, e.g. a work laptop,
    training, a sports subscription at work) are tax-free and do not.

    Attributes:
        employee: Who received it.
        date: When it was given.
        description: What it was, e.g. "Christmas hamper".
        kind: Free space or targeted exemption.
        amount: Cost including VAT.
        created_at: When it was logged.
    """

    class Kind(models.TextChoices):
        """How the WKR treats the perk."""

        FREE_SPACE = "free_space", "Free space (vrije ruimte)"
        TARGETED = "targeted", "Targeted exemption (gerichte vrijstelling)"

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="wkr_benefits")
    date = models.DateField()
    description = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.FREE_SPACE)
    amount = _money("Amount incl. VAT")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "pk"]
        constraints: ClassVar = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="wkrbenefit_positive"),
        ]

    def __str__(self) -> str:
        """Return the description."""
        return self.description

    @property
    def counts(self) -> bool:
        """True when it uses the WKR budget (free space)."""
        return self.kind == self.Kind.FREE_SPACE


class ManagementAgreement(TenantModel):
    """A management agreement: one group company makes its director available to another.

    Typical set-up: the director-shareholder is employed by the holding and
    works as director of the operating BV; the BV pays the holding a monthly
    management fee and the holding pays the salary.

    Attributes:
        company: The provider that employs the director (usually the holding).
        client: The company that receives the services and pays the fee.
        director: The employee who does the work.
        start_date: Effective date.
        end_date: End date, if ended.
        services: What the provider does for the client.
        hours_per_week: Expected time spent.
        fee_basis: How the fee is set.
        monthly_fee: Fixed fee per month excluding VAT.
        markup_pct: Margin on top of the cost for a cost-plus fee.
        hourly_rate: Rate per hour for an hourly fee.
        other_costs: Other yearly costs of the provider for this work
            (insurance, car, phone) that the fee should cover.
        notice_months: Notice period.
        signed_at: Place of signing.
        notes: Free text.
        created_at: When added.
    """

    class Basis(models.TextChoices):
        """How the fee is set."""

        FIXED = "fixed", "Fixed monthly fee"
        COST_PLUS = "cost_plus", "Cost plus a margin"
        HOURLY = "hourly", "Hours times a rate"

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="management_agreements"
    )
    client = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="management_agreements_received"
    )
    director = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    services = models.TextField(
        default="Acting as statutory director and managing the company's day-to-day business."
    )
    hours_per_week = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("40.00"))
    fee_basis = models.CharField(max_length=10, choices=Basis.choices, default=Basis.FIXED)
    monthly_fee = _money("Monthly fee excl. VAT")
    markup_pct = _pct("Margin on cost %", "5.00")
    hourly_rate = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    other_costs = _money(
        "Other yearly costs for this work",
        help_text="E.g. insurance, car and phone of the director, paid by the provider.",
    )
    notice_months = models.PositiveSmallIntegerField("Notice period (months)", default=3)
    signed_at = models.CharField("Place of signing", max_length=100, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["company", "-start_date"]
        constraints: ClassVar = [
            models.CheckConstraint(
                condition=~Q(company=models.F("client")), name="mgmtagreement_two_companies"
            ),
        ]

    def __str__(self) -> str:
        """Return "provider to client"."""
        return f"Management agreement {self.company} to {self.client}"

    def active_on(self, day: dt.date) -> bool:
        """Whether the agreement runs on a date.

        Args:
            day: The date.

        Returns:
            True between start and end.
        """
        return self.start_date <= day and (self.end_date is None or self.end_date >= day)


class ManagementFeeCharge(TenantModel):
    """One month's management fee: the invoice in the provider and the bill in the client.

    Attributes:
        agreement: The agreement.
        year: Calendar year.
        month: Month 1-12.
        amount: Fee excluding VAT.
        invoice: The provider's sales invoice (a draft until finalised).
        bill: The client's purchase bill (a draft until approved).
        created_at: When prepared.
    """

    agreement = models.ForeignKey(
        ManagementAgreement, on_delete=models.CASCADE, related_name="charges"
    )
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    amount = _money()
    invoice = models.OneToOneField(
        Invoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    bill = models.OneToOneField(
        Bill, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["agreement", "-year", "-month"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["agreement", "year", "month"], name="mgmtcharge_unique"
            ),
        ]

    def __str__(self) -> str:
        """Return e.g. "Management fee 03-2026"."""
        return f"Management fee {self.month:02d}-{self.year}"


class FeeReview(TenantModel):
    """The yearly arm's-length review of a management fee.

    Attributes:
        agreement: The agreement.
        year: Calendar year reviewed.
        market_hourly_rate: What an independent interim manager would charge per hour.
        market_source: Where that rate comes from.
        functions: What the director does, which assets are used and which
            risks each company carries.
        conclusion: The outcome, e.g. the fee stays or changes.
        reviewed_on: Date of the review.
        reviewed_by: Who did it.
    """

    agreement = models.ForeignKey(
        ManagementAgreement, on_delete=models.CASCADE, related_name="reviews"
    )
    year = models.PositiveSmallIntegerField()
    market_hourly_rate = models.DecimalField(
        "Market rate per hour", max_digits=18, decimal_places=2, null=True, blank=True
    )
    market_source = models.TextField("Where the market rate comes from", blank=True)
    functions = models.TextField(
        "Functions, assets and risks",
        blank=True,
        help_text="What the director does for the client, who carries the business risk.",
    )
    conclusion = models.TextField(blank=True)
    reviewed_on = models.DateField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["agreement", "-year"]
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["agreement", "year"], name="feereview_unique"),
        ]

    def __str__(self) -> str:
        """Return e.g. "Fee review 2026"."""
        return f"Fee review {self.year}"
