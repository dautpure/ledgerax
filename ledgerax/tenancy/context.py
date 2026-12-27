"""Work out which account and company a signed-in user is working in.

The active company is kept in the session (``active_company_id``). This
module resolves it into a :class:`TenantContext`, checking the user is still
allowed to see it, and lists the companies for the company switcher.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.http import HttpRequest

from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User

if TYPE_CHECKING:
    from ledgerax.modules.rules import CompanyModules

SESSION_KEY = "active_company_id"
#: Active company inside a read-only "log in as" session (kept separate).
LOGIN_AS_SESSION_KEY = "ledgerax_login_as_company"


def company_session_key(request: HttpRequest) -> str:
    """Return the session key that holds the active company for this request.

    Args:
        request: The current request.

    Returns:
        :data:`LOGIN_AS_SESSION_KEY` during a read-only session, else
        :data:`SESSION_KEY`.
    """
    return LOGIN_AS_SESSION_KEY if getattr(request, "login_as", None) else SESSION_KEY


#: Roles that may see salaries and payroll screens.
PAYROLL_ROLES = frozenset({"owner", "accountant", "accountant_read", "admin"})


@dataclass
class TenantContext:
    """What the current request is scoped to.

    Attributes:
        account: The active account, or None if the user has no access yet.
        company: The active company, or None if the account has none.
        role: The user's role in the active company; ``"admin"`` for a
            customer admin without a membership.
        is_account_admin: True if the user is customer admin of the active
            account.
        companies: Companies the user can switch to in the active account.
        accounts: All accounts the user belongs to.
        other_clients: Companies the user can open in their other accounts,
            per account. An accountant who works for several customers
            switches between them here.
    """

    account: Account | None = None
    company: Company | None = None
    role: str | None = None
    is_account_admin: bool = False
    companies: list[Company] = field(default_factory=list)
    accounts: list[Account] = field(default_factory=list)
    other_clients: list[tuple[Account, list[Company]]] = field(default_factory=list)
    _modules: CompanyModules | None = field(default=None, repr=False, compare=False)

    @property
    def modules(self) -> CompanyModules:
        """The modules the active company sees, worked out once per request."""
        if self._modules is None:
            from ledgerax.modules.rules import modules_for

            self._modules = modules_for(self.company)
        return self._modules

    @property
    def sees_payroll(self) -> bool:
        """True for owners, accountants and customer admins, who may see salaries."""
        return self.role in PAYROLL_ROLES

    @property
    def role_label(self) -> str:
        """The role in plain words, e.g. "Accountant (read-only)"; "" without one."""
        if self.role == "admin":
            return "Customer admin"
        return str(dict(Membership.Role.choices).get(self.role or "", ""))


def _other_clients(
    user: User, links: list[AccountUser], active: AccountUser
) -> list[tuple[Account, list[Company]]]:
    """List the companies a user can open outside the active account.

    One query covers every membership; only accounts where the user is
    customer admin (who sees companies without a membership) need their own.
    Must run with the user's RLS context and no active account.

    Args:
        user: The signed-in user.
        links: All the user's account links.
        active: The link of the active account, which is left out.

    Returns:
        ``(account, companies)`` in account order, without empty accounts.
    """
    others = [link for link in links if link.pk != active.pk]
    if not others:
        return []
    found: dict[int, list[Company]] = {link.account_id: [] for link in others}
    for company in Company.objects.filter(memberships__user=user, account__in=found).order_by(
        "name"
    ):
        found[company.account_id].append(company)
    for link in others:
        if link.is_admin:
            with tenant_context(link.account_id, user.pk):
                found[link.account_id] = companies_for(user, link.account)
    return [(link.account, found[link.account_id]) for link in others if found[link.account_id]]


def companies_for(user: User, account: Account) -> list[Company]:
    """List the companies a user may open within one account.

    Account admins see every company; other users only those where they
    have a membership. Must run with the account's RLS context active.

    Args:
        user: The signed-in user.
        account: The account to look in.

    Returns:
        Companies ordered by name.
    """
    link = AccountUser.objects.filter(account=account, user=user).first()
    qs = Company.objects.filter(account=account)
    if not (link and link.is_admin):
        qs = qs.filter(memberships__user=user)
    return list(qs.order_by("name"))


def resolve(
    user: User, requested_company_id: int | None, *, account_id: int | None = None
) -> TenantContext:
    """Resolve the tenant context for a user.

    Uses the requested company if the user may see it, otherwise the first
    company they can see. Reads are done with the user's own RLS context,
    which shows their account links and memberships across accounts.

    Args:
        user: The signed-in user.
        requested_company_id: Company id stored in the session, if any.
        account_id: Only consider this account (a customer admin's read-only
            session must never show the user's other customers).

    Returns:
        The resolved context (empty when the user has no account yet).
    """
    with tenant_context(None, user.pk):
        link_qs = AccountUser.objects.filter(user=user)
        if account_id is not None:
            link_qs = link_qs.filter(account_id=account_id)
        links = list(link_qs.select_related("account").order_by("account__name"))
        accounts = [link.account for link in links]
        preferred_account_id = None
        if requested_company_id:
            m = Membership.objects.filter(user=user, company_id=requested_company_id).first()
            linked = {lk.account_id for lk in links}
            preferred_account_id = m.account_id if m and m.account_id in linked else None
            if preferred_account_id is None:
                # Account admins may open companies without a membership; the
                # company row is only visible inside its account's context.
                for link in links:
                    if link.is_admin:
                        with tenant_context(link.account_id, user.pk):
                            if Company.objects.filter(pk=requested_company_id).exists():
                                preferred_account_id = link.account_id
                                break
    if not links:
        return TenantContext()
    link = next((lk for lk in links if lk.account_id == preferred_account_id), links[0])
    with tenant_context(None, user.pk):
        other_clients = _other_clients(user, links, link)
    with tenant_context(link.account_id, user.pk):
        companies = companies_for(user, link.account)
        company = next((c for c in companies if c.pk == requested_company_id), None)
        company = company or (companies[0] if companies else None)
        role = None
        if company is not None:
            membership = Membership.objects.filter(user=user, company=company).first()
            role = membership.role if membership else ("admin" if link.is_admin else None)
    return TenantContext(
        account=link.account,
        company=company,
        role=role,
        is_account_admin=link.is_admin,
        companies=companies,
        accounts=accounts,
        other_clients=other_clients,
    )
