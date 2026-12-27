"""Getting-started checklist and greeting for the dashboard.

The checklist is computed from real data only: a step is done when the
database says so, and steps for modules that do not exist yet show the
roadmap phase that delivers them instead of a fake call to action.
"""

from __future__ import annotations

from dataclasses import dataclass

from ledgerax.bank.models import BankTransaction
from ledgerax.compliance.models import ComplianceProfile
from ledgerax.tenancy.models import Company


@dataclass(frozen=True)
class SetupStep:
    """One row of the getting-started checklist.

    Attributes:
        title: Short imperative label, e.g. "Create your first invoice".
        detail: One sentence on why the step matters.
        done: True when the data shows the step is complete.
        slug: Navigation slug of a module that is not built yet ("" for none).
        phase: Roadmap phase that delivers the step; 0 means available now.
        url_name: URL name of the screen that completes the step, if built.
    """

    title: str
    detail: str
    done: bool
    slug: str = ""
    phase: int = 0
    url_name: str = ""


def greeting(hour: int) -> str:
    """Return a time-of-day greeting.

    Args:
        hour: Local hour of the day, 0-23.

    Returns:
        "Good morning", "Good afternoon" or "Good evening".
    """
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 18:
        return "Good afternoon"
    return "Good evening"


def setup_steps(company: Company, member_count: int, invoices: int = 0) -> list[SetupStep]:
    """Build the getting-started checklist for a company.

    Args:
        company: The active company.
        member_count: Number of people with a role in the company.
        invoices: Number of finalised invoices.

    Returns:
        The steps in the order a new company should do them.
    """
    return [
        SetupStep(
            "Add KvK and VAT numbers",
            "They appear on every invoice and VAT return.",
            bool(company.kvk_number and company.vat_number),
            url_name="web:company",
        ),
        SetupStep(
            "Invite your accountant or team",
            "Give each person their own login and role.",
            member_count > 1,
        ),
        SetupStep(
            "Create your first invoice",
            "Numbered, VAT-correct and posted to the ledger.",
            invoices > 0,
            url_name="sales:create",
        ),
        SetupStep(
            "Upload a bank statement",
            "Upload your bank statement and link payments to invoices and bills.",
            BankTransaction.objects.filter(company=company).exists(),
            url_name="bank:upload",
        ),
        SetupStep(
            "Plan your filing deadlines",
            "VAT, Vpb and annual accounts with reminders.",
            ComplianceProfile.objects.filter(company=company).exists(),
            url_name="compliance:settings",
        ),
    ]
