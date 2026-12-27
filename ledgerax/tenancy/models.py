"""Tenancy model: Account -> Companies + Users, with a role per company.

* :class:`Account` is the customer that gets billed (the tenant). Every
  tenant row in the database carries its ``account_id`` and PostgreSQL
  row-level security keeps accounts apart.
* :class:`Company` is a legal entity (holding BV, werk-BV, eenmanszaak) with
  its own ledger, KvK number and VAT number. An account has many companies.
* :class:`AccountUser` links a :class:`~ledgerax.users.models.User` to an
  account. Customer admins (``is_admin``) manage the account and see every
  company in it.
* :class:`Membership` gives a user a role in one company: owner, member,
  accountant, accountant (read-only) or read-only.
"""

from __future__ import annotations

import secrets
from typing import ClassVar

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils.text import slugify


def receipt_ai_choices() -> list[tuple[str, str]]:
    """Choices for AI receipt reading, from :mod:`ledgerax.receipts.ai_models`.

    Returns:
        ``(code, label)`` pairs; the empty code means off.
    """
    from ledgerax.receipts.ai_models import choices

    return choices()


class Account(models.Model):
    """The customer that subscribes to Ledgerax and is billed.

    Attributes:
        name: Display name, usually the owner's name or the group name.
        slug: URL-safe unique identifier.
        is_demo: True when created by the demo-data generator; only demo
            accounts (and everything under them) are removed by ``purge_demo``.
        plan: The pricing plan the account is on. New sign-ups start on the
            default plan; the customer admin or platform admin can change it.
        plan_alert: The last "80% of plan" alert sent to the platform admins,
            so the same usage is not reported twice (see
            :mod:`ledgerax.plans.usage`).
        receipt_ai_model: Which AI model reads the receipts of this account;
            empty means AI reading is off. Only the platform admin sets it (see
            :mod:`ledgerax.receipts.ai_access`).
        created_at: When the account was created.
    """

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=80, unique=True)
    is_demo = models.BooleanField(default=False, db_index=True)
    plan = models.ForeignKey(
        "plans.Plan", null=True, blank=True, on_delete=models.RESTRICT, related_name="+"
    )
    plan_alert = models.CharField(max_length=200, blank=True, db_default="", editable=False)
    receipt_ai_model = models.CharField(
        "AI receipt reading",
        max_length=40,
        blank=True,
        default="",
        db_default="",
        choices=receipt_ai_choices,
        help_text="Off until the customer asks for it. The customer never sees the model. "
        "A change works at once, for receipts read from then on.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "customer account"

    def __str__(self) -> str:
        """Return the account name."""
        return self.name

    def save(self, *args: object, **kwargs: object) -> None:
        """Fill in a unique slug from the name on first save.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if not self.slug:
            base = slugify(self.name)[:70] or "account"
            slug, n = base, 1
            while Account.objects.filter(slug=slug).exists():
                n += 1
                slug = f"{base}-{n}"
            self.slug = slug
        super().save(*args, **kwargs)  # type: ignore[arg-type]


class TenantModel(models.Model):
    """Abstract base for every row that belongs to one account.

    Subclasses must enable row-level security on their table in a migration
    with :func:`ledgerax.core.rls.enable_rls_sql`.
    """

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="+")

    class Meta:
        abstract = True


class Company(TenantModel):
    """A legal entity with its own books inside an account.

    Attributes:
        name: Registered name, e.g. "Forcelocker B.V.".
        legal_form: Dutch legal form, which drives the tax and filing rules.
        kvk_number: Chamber of Commerce (KvK) number, 8 digits.
        vat_number: VAT (btw) identification number, e.g. NL123456789B01.
        fiscal_year_start_month: First month of the financial year (1 = January).
        parent: Holding company that owns this one, if any. Following
            ``parent`` upwards from any company reaches the top of its group.
        ownership_percentage: Share of this company that the parent owns,
            e.g. 100.00 for a wholly owned werk-BV. Empty when unknown or
            when there is no parent.
        address_line: Street and number, printed on invoices.
        postal_code: Postcode, printed on invoices.
        city: City, printed on invoices.
        email: Address customers reply to, printed on invoices.
        iban: Bank account customers pay to, printed on invoices.
        reference: Short public company ID, e.g. ``LX-7K3M9Q``. Customers quote
            it in service requests so the platform admin finds the company.
        has_employees: Pays salary to staff, a director-shareholder (DGA)
            included. Turns on the Payroll section.
        sells_to_customers: Has commercial activity: customers, products,
            invoices and credit notes. A pure holding may have none.
        vat_status: Charges VAT, uses the KOR small business exemption, or has
            no VAT rights (e.g. a pure holding). Only "charges VAT" shows VAT returns.
        uses_timesheets: Tracks hours for customers (and, for a sole trader,
            for the 1,225-hour test).
        has_property_vehicles: Owns property or vehicles: OZB and road tax registers.
        created_at: When the company was added.

    Which modules a company sees follows from the legal form, its place in
    a group and these switches; see :mod:`ledgerax.modules.rules`.
    """

    class LegalForm(models.TextChoices):
        """Supported Dutch legal forms."""

        BV = "bv", "B.V. (operating company)"
        HOLDING_BV = "holding_bv", "Holding B.V."
        EENMANSZAAK = "eenmanszaak", "Eenmanszaak (sole proprietorship)"
        VOF = "vof", "VOF (partnership)"
        STICHTING = "stichting", "Stichting (foundation)"
        OTHER = "other", "Other"

    class VatStatus(models.TextChoices):
        """How the company deals with VAT."""

        CHARGES = "charges", "Charges VAT (quarterly returns)"
        KOR = "kor", "KOR small business exemption"
        NONE = "none", "No VAT rights"

    name = models.CharField(max_length=200)
    legal_form = models.CharField(max_length=20, choices=LegalForm.choices, default=LegalForm.BV)
    kvk_number = models.CharField("KvK number", max_length=8, blank=True)
    vat_number = models.CharField("VAT number", max_length=14, blank=True)
    fiscal_year_start_month = models.PositiveSmallIntegerField(default=1)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="subsidiaries"
    )
    ownership_percentage = models.DecimalField(
        "Ownership %",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Share of this company owned by the parent company.",
    )
    address_line = models.CharField("Address", max_length=200, blank=True, db_default="")
    postal_code = models.CharField(max_length=12, blank=True, db_default="")
    city = models.CharField(max_length=100, blank=True, db_default="")
    email = models.EmailField(blank=True, db_default="")
    iban = models.CharField("IBAN", max_length=34, blank=True, db_default="")
    reference = models.CharField(
        "Company ID", max_length=12, unique=True, null=True, blank=True, editable=False
    )
    has_employees = models.BooleanField(
        "Has employees",
        default=False,
        db_default=False,
        help_text="Count a director-shareholder (DGA) who gets a salary too.",
    )
    sells_to_customers = models.BooleanField("Sells to customers", default=True, db_default=True)
    vat_status = models.CharField(
        "VAT",
        max_length=10,
        choices=VatStatus.choices,
        default=VatStatus.CHARGES,
        db_default=VatStatus.CHARGES,
    )
    uses_timesheets = models.BooleanField("Timesheets", default=True, db_default=True)
    has_property_vehicles = models.BooleanField(
        "Property & vehicles", default=False, db_default=False
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "companies"
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["account", "name"], name="company_unique_name_per_account"
            ),
            models.CheckConstraint(
                condition=Q(ownership_percentage__isnull=True)
                | Q(ownership_percentage__gt=0, ownership_percentage__lte=100),
                name="company_ownership_0_100",
            ),
            models.CheckConstraint(condition=~Q(parent=F("pk")), name="company_not_own_parent"),
        ]

    def __str__(self) -> str:
        """Return the company name."""
        return self.name

    def save(self, *args: object, **kwargs: object) -> None:
        """Give the company its public ID on first save.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if not self.reference:
            self.reference = new_company_reference()
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def in_group(self) -> bool:
        """True when a holding owns this company or this company owns another."""
        return self.parent_id is not None or self.subsidiaries.exists()

    def clean(self) -> None:
        """Check the parent link: same account, and no loops in the group.

        Raises:
            ValidationError: If the parent is in another account, is this
                company itself or one of its subsidiaries, or an ownership
                percentage is given without a parent.
        """
        if self.parent_id is None:
            if self.ownership_percentage is not None:
                raise ValidationError(
                    {"ownership_percentage": "Choose a parent company first, or leave this empty."}
                )
            return
        if self.parent and self.parent.account_id != self.account_id:
            raise ValidationError({"parent": "The parent company must be in the same account."})
        if self.pk and (self.parent_id == self.pk or self.parent_id in self.descendant_ids()):
            raise ValidationError(
                {"parent": "A company can't be owned by itself or by one of its subsidiaries."}
            )

    def descendant_ids(self) -> set[int]:
        """Ids of every company below this one in the group, at any depth.

        Returns:
            The ids of subsidiaries, their subsidiaries, and so on.
        """
        found: set[int] = set()
        frontier = {self.pk}
        while frontier:
            children = set(
                Company.objects.filter(parent_id__in=frontier).values_list("pk", flat=True)
            )
            frontier = children - found
            found |= children
        return found


#: Letters and digits that can't be mistaken for each other (no 0/O, 1/I/L).
REFERENCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def new_company_reference() -> str:
    """Make a random public company ID such as ``LX-7K3M9Q``.

    The ID is shown on the company page and quoted in service requests.
    Uniqueness across all accounts is guaranteed by the database; the chance of
    a clash is about one in a billion, and the caller's save fails loudly then.

    Returns:
        The new ID.
    """
    return "LX-" + "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(6))


class AccountUser(TenantModel):
    """Gives a user access to an account.

    Attributes:
        user: The person.
        is_admin: Account admins manage users and billing and see every
            company in the account, with or without a company membership.
        joined_at: When the user was added to the account.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="account_links"
    )
    is_admin = models.BooleanField(default=False)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["account", "user"], name="accountuser_unique"),
        ]

    def __str__(self) -> str:
        """Return "user @ account"."""
        return f"{self.user} @ {self.account}"


#: Roles of an outside accountant. Someone with only these roles in an account
#: does not count as a user of the plan (see :mod:`ledgerax.plans.usage`).
ACCOUNTANT_ROLES = frozenset({"accountant", "accountant_read"})


class Membership(TenantModel):
    """A user's role in one company.

    An accountant who only looks (``accountant_read``) sees everything the
    accountant role sees, payroll included, but can't change anything; the
    plain read-only role does not see payroll.

    Attributes:
        company: The company the role applies to.
        user: The person.
        role: What the user may do in this company.
    """

    class Role(models.TextChoices):
        """Roles a user can have in a company."""

        OWNER = "owner", "Owner"
        MEMBER = "member", "Member"
        ACCOUNTANT = "accountant", "Accountant"
        ACCOUNTANT_READ = "accountant_read", "Accountant (read-only)"
        READ_ONLY = "read_only", "Read-only"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["company", "user"], name="membership_unique"),
        ]

    def __str__(self) -> str:
        """Return "user: role at company"."""
        return f"{self.user}: {self.get_role_display()} at {self.company}"

    def save(self, *args: object, **kwargs: object) -> None:
        """Copy the account from the company so RLS can filter on it.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        self.account_id = self.company.account_id
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    @property
    def can_write(self) -> bool:
        """True if the role may create and change bookkeeping data."""
        return self.role in {self.Role.OWNER, self.Role.MEMBER, self.Role.ACCOUNTANT}
