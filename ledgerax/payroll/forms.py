"""Forms for payroll settings, employees, payslips, the DGA salary check and the management fee."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms

from ledgerax.payroll.models import (
    OVERRIDABLE,
    Employee,
    FeeReview,
    ManagementAgreement,
    PayrollProfile,
    PayRun,
    Payslip,
    SalaryCheck,
    WkrYear,
)
from ledgerax.tenancy.models import Company
from ledgerax.web.forms import DateInput, StyledFormMixin

#: Labels of the figures that can be typed over on a payslip.
OVERRIDE_LABELS = {
    "salary": "Gross salary",
    "holiday_paid": "Holiday allowance paid",
    "car_addition": "Company car addition",
    "ruling_allowance": "30% ruling allowance",
    "pension_employee": "Employee pension",
    "pension_employer": "Employer pension",
    "wage_tax": "Wage tax withheld",
    "awf": "WW premium (AWf)",
    "aof": "WIA premium (Aof)",
    "whk": "Whk premium",
    "zvw": "Zvw levy",
}


class PayrollProfileForm(StyledFormMixin, forms.ModelForm):
    """The employer's payroll settings."""

    class Meta:
        model = PayrollProfile
        fields = (
            "payroll_tax_number",
            "large_employer",
            "whk_rate",
            "holiday_pay_month",
            "pay_day",
        )

    def clean_holiday_pay_month(self) -> int:
        """Accept 1 to 12.

        Returns:
            The month.

        Raises:
            ValidationError: Outside 1-12.
        """
        value = self.cleaned_data["holiday_pay_month"]
        if not 1 <= value <= 12:
            raise forms.ValidationError("Enter a month from 1 to 12.")
        return int(value)

    def clean_pay_day(self) -> int:
        """Accept 1 to 31.

        Returns:
            The day.

        Raises:
            ValidationError: Outside 1-31.
        """
        value = self.cleaned_data["pay_day"]
        if not 1 <= value <= 31:
            raise forms.ValidationError("Enter a day from 1 to 31.")
        return int(value)


class EmployeeForm(StyledFormMixin, forms.ModelForm):
    """Add or change an employee."""

    class Meta:
        model = Employee
        fields = (
            "name",
            "number",
            "job_title",
            "address",
            "postal_code",
            "city",
            "bsn",
            "birth_date",
            "iban",
            "start_date",
            "end_date",
            "contract_type",
            "hours_per_week",
            "monthly_salary",
            "holiday_pct",
            "holiday_monthly",
            "apply_tax_credit",
            "is_director",
            "is_dga",
            "works_at",
            "pension_employee_pct",
            "pension_employer_pct",
            "pension_franchise",
            "ruling_30",
            "ruling_end",
            "car_list_price",
            "car_electric",
            "car_contribution",
            "travel_km",
            "home_days",
            "notes",
        )
        widgets = {
            "birth_date": DateInput(),
            "start_date": DateInput(),
            "end_date": DateInput(),
            "ruling_end": DateInput(),
        }

    def __init__(self, *args: Any, group: list[Company], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["works_at"].queryset = Company.objects.filter(  # type: ignore[attr-defined]
            pk__in=[c.pk for c in group]
        )
        self.fields["works_at"].required = False

    def clean_bsn(self) -> str:
        """Check the BSN with the eleven test (elfproef).

        Returns:
            The BSN, or empty.

        Raises:
            ValidationError: If it is not a valid BSN.
        """
        bsn = (self.cleaned_data.get("bsn") or "").strip()
        if not bsn:
            return ""
        if not bsn.isdigit() or len(bsn) not in (8, 9):
            raise forms.ValidationError("A BSN has 9 digits.")
        bsn = bsn.zfill(9)
        total = sum(int(d) * w for d, w in zip(bsn[:8], range(9, 1, -1), strict=True))
        if (total - int(bsn[8])) % 11:
            raise forms.ValidationError("This is not a valid BSN (eleven test).")
        return bsn


class PayRunForm(StyledFormMixin, forms.ModelForm):
    """Pay date and notes of a draft run."""

    class Meta:
        model = PayRun
        fields = ("pay_date", "notes")
        widgets = {"pay_date": DateInput()}


class PayslipForm(StyledFormMixin, forms.ModelForm):
    """The inputs of a payslip, plus figures typed over the calculation."""

    class Meta:
        model = Payslip
        fields = ("bonus", "travel_km", "home_days", "other_allowance", "wkr_perks", "notes")

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        overrides = self.instance.overrides or {}
        for name in OVERRIDABLE:
            self.fields[f"o_{name}"] = forms.CharField(
                label=OVERRIDE_LABELS[name],
                required=False,
                initial=overrides.get(name, ""),
                widget=forms.TextInput(
                    attrs={
                        "class": "input text-right tabular-nums",
                        "placeholder": f"{getattr(self.instance, name)}",
                        "inputmode": "decimal",
                    }
                ),
            )

    @property
    def override_fields(self) -> list[forms.BoundField]:
        """The override inputs, for the template."""
        return [self[f"o_{name}"] for name in OVERRIDABLE]

    def clean(self) -> dict[str, Any]:
        """Turn the override inputs into the ``overrides`` dict.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        overrides: dict[str, str] = {}
        for name in OVERRIDABLE:
            raw = (data.get(f"o_{name}") or "").strip().replace(",", ".")
            if not raw:
                continue
            try:
                value = Decimal(raw)
            except InvalidOperation:
                self.add_error(f"o_{name}", "Enter an amount, or leave it empty.")
                continue
            if value < 0:
                self.add_error(f"o_{name}", "Enter zero or more.")
                continue
            overrides[name] = str(value.quantize(Decimal("0.01")))
        self.instance.overrides = overrides
        return data


class SalaryCheckForm(StyledFormMixin, forms.ModelForm):
    """The DGA's customary salary inputs."""

    class Meta:
        model = SalaryCheck
        fields = (
            "comparable_salary",
            "comparable_description",
            "lower_justified",
            "justification",
            "resolution_date",
            "notes",
        )
        widgets = {"resolution_date": DateInput()}


class WkrYearForm(StyledFormMixin, forms.ModelForm):
    """WKR costs outside payroll."""

    class Meta:
        model = WkrYear
        fields = ("other_costs", "notes")


class ManagementAgreementForm(StyledFormMixin, forms.ModelForm):
    """Set up or change a management agreement (on the provider's side)."""

    class Meta:
        model = ManagementAgreement
        fields = (
            "client",
            "director",
            "start_date",
            "end_date",
            "services",
            "hours_per_week",
            "fee_basis",
            "monthly_fee",
            "markup_pct",
            "hourly_rate",
            "other_costs",
            "notice_months",
            "signed_at",
            "notes",
        )
        widgets = {"start_date": DateInput(), "end_date": DateInput()}

    def __init__(
        self, *args: Any, clients: list[Company], directors: list[Employee], **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.fields["client"].queryset = Company.objects.filter(  # type: ignore[attr-defined]
            pk__in=[c.pk for c in clients]
        )
        self.fields["director"].queryset = Employee.objects.filter(  # type: ignore[attr-defined]
            pk__in=[e.pk for e in directors]
        )

    def clean(self) -> dict[str, Any]:
        """Require the figure the chosen fee basis needs.

        Returns:
            The cleaned data.
        """
        data = super().clean() or {}
        basis = data.get("fee_basis")
        if basis == ManagementAgreement.Basis.HOURLY and not data.get("hourly_rate"):
            self.add_error("hourly_rate", "Enter the rate per hour.")
        if basis == ManagementAgreement.Basis.FIXED and not data.get("monthly_fee"):
            self.add_error("monthly_fee", "Enter the monthly fee, or pick cost plus a margin.")
        if basis == ManagementAgreement.Basis.COST_PLUS and not data.get("director"):
            self.add_error("director", "Cost plus needs the director whose salary it covers.")
        end, start = data.get("end_date"), data.get("start_date")
        if end and start and end < start:
            self.add_error("end_date", "The end date is before the start date.")
        return data


class FeeReviewForm(StyledFormMixin, forms.ModelForm):
    """The yearly arm's-length review."""

    class Meta:
        model = FeeReview
        fields = ("market_hourly_rate", "market_source", "functions", "conclusion", "reviewed_on")
        widgets = {"reviewed_on": DateInput()}
