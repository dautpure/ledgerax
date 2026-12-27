"""Compliance settings per company and the deadlines on its calendar."""

from __future__ import annotations

import datetime as dt
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from ledgerax.tenancy.models import Company, TenantModel


class ComplianceProfile(TenantModel):
    """What applies to a company, so the calendar shows the right deadlines.

    Attributes:
        company: The company.
        runs_payroll: Pays salary (e.g. to the DGA): monthly wage tax return
            and the yearly salary statement (jaaropgave).
        files_icp: Supplies to EU businesses: quarterly ICP listing.
        has_management_fee: Charges or pays a management fee in the group:
            yearly arm's-length review of the agreement.
        provisional_vpb: Pays a provisional Vpb assessment in monthly terms.
        dga_income_tax: Remind about the director-shareholder's personal
            income tax return (box 1 and 2).
        provisional_income_tax: Pays a provisional income tax and Zvw
            assessment in monthly terms (the owner of an eenmanszaak or VOF).
        works_for_clients: Works through client contracts: yearly Wet DBA
            check (employment status of the work).
        insurance_name: Professional liability insurance, e.g. the insurer.
        insurance_expires_on: When the current policy ends; the calendar
            reminds to renew and send proof to clients.
        reminder_days: Days before a deadline when reminders go out, e.g. "14,3".
    """

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name="compliance_profile"
    )
    runs_payroll = models.BooleanField("Pays salary (wage tax returns)", default=False)
    files_icp = models.BooleanField("Sells to EU businesses (ICP listing)", default=False)
    has_management_fee = models.BooleanField("Management fee agreement in the group", default=False)
    provisional_vpb = models.BooleanField(
        "Pays provisional Vpb in monthly terms (voorlopige aanslag)", default=False
    )
    dga_income_tax = models.BooleanField(
        "Remind me of the DGA's personal income tax return", default=False
    )
    provisional_income_tax = models.BooleanField(
        "Pays provisional income tax and Zvw in monthly terms (voorlopige aanslag IB)",
        default=False,
    )
    works_for_clients = models.BooleanField(
        "Works for clients on contracts (yearly Wet DBA check)", default=False
    )
    insurance_name = models.CharField(
        "Professional liability insurance", max_length=120, blank=True
    )
    insurance_expires_on = models.DateField("Insurance runs until", null=True, blank=True)
    reminder_days = models.CharField(
        "Remind me this many days before",
        max_length=40,
        default="14,3",
        help_text="Comma-separated, e.g. 14,3.",
    )

    def __str__(self) -> str:
        """Return "Compliance settings of company"."""
        return f"Compliance settings of {self.company}"

    @property
    def reminder_offsets(self) -> list[int]:
        """Reminder days as numbers, largest first (invalid entries skipped)."""
        days = {int(p) for p in self.reminder_days.replace(" ", "").split(",") if p.isdigit()}
        return sorted((d for d in days if 0 <= d <= 90), reverse=True)


class ComplianceTask(TenantModel):
    """One deadline on a company's compliance calendar.

    Generated tasks carry a stable ``key`` (e.g. ``vat-2026-Q4``) so the
    calendar can be rebuilt without duplicates; tasks the user adds have no
    key.

    Attributes:
        company: The company.
        key: Stable identifier of a generated task; empty for own tasks.
        kind: What sort of obligation it is.
        title: What to do.
        detail: Plain-language explanation.
        period_label: Period it covers, e.g. "Q4 2026" or "FY2026".
        due_date: Deadline.
        status: Open, done or not applicable.
        done_on: When it was marked done.
        done_by: Who marked it.
        note: The user's note, e.g. a reference number.
        link: In-app path to the screen that handles it.
        reminders_sent: Reminder offsets (days) already e-mailed.
        created_at: When it was added.
    """

    class Kind(models.TextChoices):
        """Kinds of obligation."""

        VAT = "vat", "VAT return"
        ICP = "icp", "ICP listing"
        OSS = "oss", "OSS return"
        ANNUAL_ACCOUNTS = "annual_accounts", "Annual accounts"
        KVK_FILING = "kvk_filing", "KvK filing"
        YEAR_CLOSE = "year_close", "Year-end close"
        VPB = "vpb", "Corporate income tax"
        PROVISIONAL_VPB = "provisional_vpb", "Provisional Vpb"
        DIVIDEND_TAX = "dividend_tax", "Dividend tax"
        PAYROLL = "payroll", "Wage tax"
        JAAROPGAVE = "jaaropgave", "Salary statement"
        SALARY_NORM = "salary_norm", "DGA salary"
        UBO = "ubo", "UBO register"
        MANAGEMENT_FEE = "management_fee", "Management fee"
        DBA = "dba", "Wet DBA"
        INSURANCE = "insurance", "Insurance"
        OZB = "ozb", "Property tax (OZB)"
        MRB = "mrb", "Road tax (MRB)"
        INCOME_TAX = "income_tax", "Income tax"
        PROVISIONAL_IB = "provisional_ib", "Provisional income tax"
        RETENTION = "retention", "Record keeping"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        """Task status."""

        OPEN = "open", "Open"
        DONE = "done", "Done"
        SKIPPED = "skipped", "Not applicable"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="compliance_tasks")
    key = models.CharField(max_length=60, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.OTHER)
    title = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    period_label = models.CharField("Period", max_length=40, blank=True)
    due_date = models.DateField(db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    done_on = models.DateField(null=True, blank=True)
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    note = models.CharField(max_length=200, blank=True)
    link = models.CharField(max_length=200, blank=True)
    reminders_sent = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "company", "title"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["company", "key"], condition=~Q(key=""), name="compliancetask_unique_key"
            ),
        ]

    def __str__(self) -> str:
        """Return "title (due date)"."""
        return f"{self.title} ({self.due_date:%d-%m-%Y})"

    @property
    def is_open(self) -> bool:
        """True while the task still needs doing."""
        return self.status == self.Status.OPEN

    @property
    def is_custom(self) -> bool:
        """True for a task the user added."""
        return not self.key

    def days_left(self, today: dt.date | None = None) -> int:
        """Days until the deadline (negative when overdue).

        Args:
            today: Reference date (defaults to today).

        Returns:
            The number of days.
        """
        return (self.due_date - (today or dt.date.today())).days
