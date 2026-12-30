"""Generate and delete demo data.

Demo accounts are flagged ``is_demo=True`` and demo users ``is_demo=True``.
Deleting removes only flagged rows, so real data is never touched. Both
operations refuse to run unless ``LEDGERAX_DEMO_TOOLS_ENABLED`` is true, which
is hard-wired to false in production settings.
"""

from __future__ import annotations

from dataclasses import astuple, dataclass
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ledgerax.attachments.models import Attachment
from ledgerax.bank.models import BankTransaction
from ledgerax.books.models import VatUnity, VatUnityMember
from ledgerax.catalog.models import Item
from ledgerax.core import audit
from ledgerax.core.rls import bypass_rls
from ledgerax.crm.models import Contact
from ledgerax.demo.assettax_demo import seed_company_assettax
from ledgerax.demo.attachments_demo import seed_company_attachments
from ledgerax.demo.bank_demo import seed_company_bank
from ledgerax.demo.billing_demo import seed_account_billing
from ledgerax.demo.books_demo import BooksCounts, seed_company_books
from ledgerax.demo.compliance_demo import seed_company_compliance, seed_handled_history
from ledgerax.demo.factories import (
    AccountFactory,
    AccountUserFactory,
    CompanyFactory,
    MembershipFactory,
    UserFactory,
    fake,
)
from ledgerax.demo.invoice_design_demo import seed_invoice_design
from ledgerax.demo.mileage_demo import seed_company_mileage
from ledgerax.demo.outbox_demo import seed_sent_mails
from ledgerax.demo.owner_demo import seed_company_owner
from ledgerax.demo.payroll_demo import seed_company_payroll
from ledgerax.demo.quotes_demo import seed_company_quotes
from ledgerax.demo.receipts_demo import seed_company_receipts
from ledgerax.demo.reminders_demo import seed_reminders
from ledgerax.demo.reserve_demo import seed_reserve
from ledgerax.demo.vat_correction_demo import seed_vat_correction
from ledgerax.demo.vatschemes_demo import seed_kor_company, seed_oss_company
from ledgerax.payroll.models import Employee
from ledgerax.plans.models import Plan
from ledgerax.purchases.models import Bill, Expense
from ledgerax.receipts import ai_models
from ledgerax.sales.models import Invoice
from ledgerax.signup.models import JoinRequest, Signup
from ledgerax.tenancy.models import Account, Company, Membership
from ledgerax.timesheets.models import TimeEntry
from ledgerax.users.models import User


class DemoToolsDisabledError(RuntimeError):
    """Raised when demo tools are used where they are switched off (production)."""


@dataclass(frozen=True)
class DemoSummary:
    """Counts of demo rows created or deleted.

    Attributes:
        accounts: Number of accounts.
        companies: Number of companies.
        users: Number of users.
        memberships: Number of company memberships.
        contacts: Customers and suppliers.
        time_entries: Timesheet entries.
        invoices: Invoices and credit notes.
        bills: Supplier bills.
        expenses: Expenses.
        items: Products and services.
        bank_lines: Imported bank statement lines.
        employees: Employees on the payroll.
        attachments: Files attached to records.
    """

    accounts: int = 0
    companies: int = 0
    users: int = 0
    memberships: int = 0
    contacts: int = 0
    time_entries: int = 0
    invoices: int = 0
    bills: int = 0
    expenses: int = 0
    items: int = 0
    bank_lines: int = 0
    employees: int = 0
    attachments: int = 0

    def __str__(self) -> str:
        """Return a one-line summary for messages and logs."""
        return (
            f"{self.accounts} accounts, {self.companies} companies, "
            f"{self.users} users, {self.memberships} memberships, "
            f"{self.invoices} invoices, {self.bills} bills, {self.expenses} expenses, "
            f"{self.time_entries} time entries, {self.items} items, "
            f"{self.bank_lines} bank lines, {self.employees} employees, "
            f"{self.attachments} attachments"
        )

    def __add__(self, other: DemoSummary) -> DemoSummary:
        """Add two summaries field by field.

        Args:
            other: Another summary.

        Returns:
            The sum.
        """
        return DemoSummary(*(a + b for a, b in zip(astuple(self), astuple(other), strict=True)))


def ensure_enabled() -> None:
    """Stop if demo tools are disabled in this environment.

    Raises:
        DemoToolsDisabledError: If ``LEDGERAX_DEMO_TOOLS_ENABLED`` is false.
    """
    if not settings.LEDGERAX_DEMO_TOOLS_ENABLED or settings.LEDGERAX_ENV == "prod":
        raise DemoToolsDisabledError("Demo-data tools are disabled in this environment.")


#: Password of every demo user.
DEMO_PASSWORD = "ledgerax-demo"  # noqa: S105 - demo data only, never in production


def _demo_unity(holding: Company, werk_bv: Company) -> VatUnity:
    """Put a demo holding and its werk-BV in a VAT unity, the werk-BV representing it.

    Args:
        holding: The demo holding.
        werk_bv: The first operating company.

    Returns:
        The unity.
    """
    unity = VatUnity.objects.create(
        account_id=holding.account_id,
        name=f"{holding.name} c.s.",
        vat_number=f"NL{fake.numerify('#########')}B01",
        representative=werk_bv,
    )
    for company in (holding, werk_bv):
        VatUnityMember.objects.create(account_id=holding.account_id, unity=unity, company=company)
    return unity


def _seed_account() -> DemoSummary:
    """Create one demo account: a three-level group of companies and four users.

    The group is a holding at the top that owns one or two operating BVs
    (100%) and an intermediate holding (100%), which in turn owns 51% of a
    venture BV. Each operating BV and the venture also get about four months
    of books (see :mod:`ledgerax.demo.books_demo`), a bank statement with
    finalised VAT quarters (see :mod:`ledgerax.demo.bank_demo`). The holding
    and the first operating BV form a VAT unity (btw-eenheid). Shareholders,
    compliance calendars, Vpb estimates and a draft dividend come from
    :mod:`ledgerax.demo.compliance_demo`; the payroll, with the owner as DGA
    employed by the holding and a management fee paid by the first werk-BV,
    from :mod:`ledgerax.demo.payroll_demo`. Demo PDFs are attached to bills,
    expenses, a customer and each operating company
    (:mod:`ledgerax.demo.attachments_demo`). The first operating BV has an
    office, a van and a leased car with OZB and road tax bills
    (:mod:`ledgerax.demo.assettax_demo`). Two more eenmanszaken show the KOR
    and the one-stop shop (:mod:`ledgerax.demo.vatschemes_demo`).

    The users are an owner of every company, who is also the customer admin,
    an accountant, an outside accountant who may only look, a member of one
    operating BV and a read-only viewer of the holding. Another
    person signed up with the first operating BV's KvK number and waits for
    the customer admin to approve their request. The account is on the
    Advanced plan when it exists (the group needs it).

    Returns:
        Counts of what was created.
    """
    surname = fake.last_name()
    account = AccountFactory(
        name=f"{surname} Group (demo)",
        plan=Plan.objects.filter(code="advanced").first(),
        # The demo inbox holds receipts read by AI, so the account has it on.
        receipt_ai_model=ai_models.DEFAULT.code,
    )
    holding = CompanyFactory(
        account=account, name=f"{surname} Holding B.V.", legal_form=Company.LegalForm.HOLDING_BV
    )
    werk_bvs = [
        CompanyFactory(
            account=account,
            parent=holding,
            ownership_percentage=Decimal(100),
            name=f"{surname} {label} B.V.",
        )
        for label in fake.random_elements(
            ["Consulting", "Digital", "Engineering", "Advies", "Solutions", "Labs"],
            length=fake.random_int(1, 2),
            unique=True,
        )
    ]
    participations = CompanyFactory(
        account=account,
        parent=holding,
        ownership_percentage=Decimal(100),
        name=f"{surname} Participaties B.V.",
        legal_form=Company.LegalForm.HOLDING_BV,
        # A pure holding: no customers of its own and no VAT rights.
        sells_to_customers=False,
        vat_status=Company.VatStatus.NONE,
        uses_timesheets=False,
    )
    venture = CompanyFactory(
        account=account,
        parent=participations,
        ownership_percentage=Decimal(51),
        name=f"{surname} Ventures B.V.",
    )
    # The owner's former sole proprietorship, kept for its last income tax year:
    # it shows the eenmanszaak sidebar (income tax, hours, private account; no
    # Vpb or dividends) with owner data from :mod:`ledgerax.demo.owner_demo`.
    sole = CompanyFactory(
        account=account,
        name=f"{surname} Advies",
        legal_form=Company.LegalForm.EENMANSZAAK,
        vat_number="",
    )
    # Two small businesses for the KOR and the one-stop shop (OSS) screens.
    studio, webshop = (
        CompanyFactory(
            account=account,
            name=f"{surname} {label}",
            legal_form=Company.LegalForm.EENMANSZAAK,
            vat_status=status,
            uses_timesheets=False,
        )
        for label, status in (
            ("Illustraties", Company.VatStatus.KOR),
            ("Webshop", Company.VatStatus.CHARGES),
        )
    )
    operating = [*werk_bvs, venture, sole]
    companies = [holding, participations, *operating, studio, webshop]
    owner = UserFactory(last_name=surname)
    member = UserFactory()
    accountant = UserFactory()
    viewer = UserFactory()
    outside_accountant = UserFactory()
    AccountUserFactory(account=account, user=owner, is_admin=True)
    for u in (member, accountant, viewer, outside_accountant):
        AccountUserFactory(account=account, user=u)
    memberships = 0
    for company in companies:
        MembershipFactory(company=company, user=owner, role=Membership.Role.OWNER)
        MembershipFactory(company=company, user=accountant, role=Membership.Role.ACCOUNTANT)
        MembershipFactory(
            company=company, user=outside_accountant, role=Membership.Role.ACCOUNTANT_READ
        )
        memberships += 3
    MembershipFactory(company=werk_bvs[0], user=member, role=Membership.Role.MEMBER)
    MembershipFactory(company=holding, user=viewer, role=Membership.Role.READ_ONLY)
    memberships += 2
    applicant = UserFactory()
    Signup.objects.create(
        user=applicant,  # type: ignore[misc]
        kvk_number=werk_bvs[0].kvk_number,  # type: ignore[misc]
        status=Signup.Status.JOIN_REQUESTED,
        confirmed_at=timezone.now(),
    )
    JoinRequest.objects.create(
        account=account,
        user=applicant,  # type: ignore[misc]
        company=werk_bvs[0],  # type: ignore[misc]
    )
    books = BooksCounts()
    for index, company in enumerate(operating):
        seed_invoice_design(company, index)  # type: ignore[arg-type]
        c = seed_company_books(company, owner)  # type: ignore[arg-type]
        books = BooksCounts(*(getattr(books, f) + getattr(c, f) for f in vars(books)))
        seed_company_quotes(company, owner)  # type: ignore[arg-type]
    seed_kor_company(studio, owner)  # type: ignore[arg-type]
    seed_oss_company(webshop, owner)  # type: ignore[arg-type]
    # The first werk-BV owns its office, a van and leases a car (OZB and road tax).
    seed_company_assettax(werk_bvs[0], owner)  # type: ignore[arg-type]
    # The holding and the first werk-BV file VAT together (btw-eenheid).
    _demo_unity(holding, werk_bvs[0])  # type: ignore[arg-type]
    # Before the bank statements, whose balances include what is booked here.
    seed_company_owner(sole, owner, werk_bvs[0])  # type: ignore[arg-type]
    # A business car with a full trip log, and a private car paid per kilometre.
    for company in (sole, werk_bvs[0]):
        seed_company_mileage(company, owner)  # type: ignore[arg-type]
    bank_lines = 0
    for company in operating:
        bank_lines += seed_company_bank(company, owner)  # type: ignore[arg-type]
    # An invoice found after its quarter was filed, for the Suppletie helper.
    seed_vat_correction(sole, owner)  # type: ignore[arg-type]
    for company in operating:
        seed_reminders(company, owner)  # type: ignore[arg-type]
        seed_sent_mails(company, owner)  # type: ignore[arg-type]
    seed_company_compliance(holding, companies, operating, owner)  # type: ignore[arg-type]
    employees = seed_company_payroll(holding, werk_bvs[0], owner)  # type: ignore[arg-type]
    seed_handled_history(companies, owner)  # type: ignore[arg-type]
    for company in operating:
        seed_company_attachments(company, owner)  # type: ignore[arg-type]
    # The receipt inbox: two to review (one by e-mail), two booked, one rejected.
    seed_company_receipts(sole, owner)  # type: ignore[arg-type]
    # Last, when the profit is final. Tax money: too little on the savings account of
    # one company, a virtual pot that is on track in the other.
    seed_reserve(sole, owner, pot=False)  # type: ignore[arg-type]
    seed_reserve(werk_bvs[0], owner, pot=True)  # type: ignore[arg-type]
    seed_process_lists(owner, account)  # type: ignore[arg-type]
    # Ledgerax's own monthly plan invoices to this customer (paid, open, overdue).
    seed_account_billing(account)  # type: ignore[arg-type]
    account_id: int = holding.account_id  # type: ignore[attr-defined]
    return DemoSummary(
        accounts=1,
        companies=len(companies),
        users=6,
        memberships=memberships,
        contacts=Contact.objects.filter(account_id=account_id).count(),
        time_entries=books.time_entries,
        invoices=Invoice.objects.filter(account_id=account_id).count(),
        bills=Bill.objects.filter(account_id=account_id).count(),
        expenses=Expense.objects.filter(account_id=account_id).count(),
        items=Item.objects.filter(account_id=account_id).count(),
        bank_lines=bank_lines,
        employees=employees,
        # Counted in the database: booking the payroll also files payslips.
        attachments=Attachment.objects.filter(account_id=account_id).count(),
    )


#: The demo owner's own process lists: folder name -> process codes, with one subfolder.
DEMO_LISTS = {
    "Month-end routine": [
        "import-bank",
        "reconcile-bank",
        "register-bill",
        "chase-payments",
        "wage-tax-return",
    ],
    "Year-end with Jasper": ["year-end", "annual-accounts", "kvk-filing", "vpb-return"],
}


def seed_process_lists(owner: User, account: Account) -> int:
    """Give the demo owner a few folders under "My processes".

    Args:
        owner: The demo account's owner.
        account: The demo account.

    Returns:
        Number of folders made.
    """
    from ledgerax.processes import lists

    root = lists.root_for(owner, account)
    made = 0
    for name, codes in DEMO_LISTS.items():
        folder = lists.create_folder(root, name)
        made += 1
        for code in codes:
            lists.add_process(folder, code)
        if name == "Month-end routine":
            sub = lists.create_folder(folder, "Before the VAT return")
            made += 1
            for code in ("vat-return", "icp-listing"):
                lists.add_process(sub, code)
    return made


def seed_demo(accounts: int = 3) -> DemoSummary:
    """Create demo accounts with companies, users and memberships.

    Each account's owner is its customer admin. Platform admins are never
    added to demo accounts; they look inside with a read-only "log in as"
    session.

    Args:
        accounts: How many demo accounts to create (1 to 50).

    Returns:
        Counts of what was created.

    Raises:
        DemoToolsDisabledError: In environments where demo tools are off.
        ValueError: If ``accounts`` is out of range.
    """
    ensure_enabled()
    if not 1 <= accounts <= 50:
        raise ValueError("accounts must be between 1 and 50")
    total = DemoSummary()
    with bypass_rls(), transaction.atomic():
        for _ in range(accounts):
            total = total + _seed_account()
        audit.record("demo.seed", summary=f"Generated demo data: {total}")
    return total


def demo_counts() -> DemoSummary:
    """Count the demo data that currently exists.

    Returns:
        Counts of demo accounts, their companies and memberships, and demo users.
    """
    with bypass_rls():
        demo_accounts = Account.objects.filter(is_demo=True)
        return DemoSummary(
            accounts=demo_accounts.count(),
            companies=Company.objects.filter(account__in=demo_accounts).count(),
            users=User.objects.filter(is_demo=True).count(),
            memberships=Membership.objects.filter(account__in=demo_accounts).count(),
            contacts=Contact.objects.filter(account__in=demo_accounts).count(),
            time_entries=TimeEntry.objects.filter(account__in=demo_accounts).count(),
            invoices=Invoice.objects.filter(account__in=demo_accounts).count(),
            bills=Bill.objects.filter(account__in=demo_accounts).count(),
            expenses=Expense.objects.filter(account__in=demo_accounts).count(),
            items=Item.objects.filter(account__in=demo_accounts).count(),
            bank_lines=BankTransaction.objects.filter(account__in=demo_accounts).count(),
            employees=Employee.objects.filter(account__in=demo_accounts).count(),
            attachments=Attachment.objects.filter(account__in=demo_accounts).count(),
        )


def purge_demo() -> DemoSummary:
    """Delete every demo account (with its companies and links) and every demo user.

    Real accounts and users are never deleted, even if a demo user was linked
    to a real account by hand: that link is removed together with the user.

    Returns:
        Counts of what was deleted.

    Raises:
        DemoToolsDisabledError: In environments where demo tools are off.
    """
    ensure_enabled()
    with bypass_rls(), transaction.atomic():
        before = demo_counts()
        Account.objects.filter(is_demo=True).delete()
        User.objects.filter(is_demo=True, is_superuser=False, is_staff=False).delete()
        audit.record("demo.purge", summary=f"Deleted demo data: {before}")
    return before
