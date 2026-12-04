"""Work out which account and company a signed-in user is working in.

The active company is kept in the session (``active_company_id``). This
module resolves it into a :class:`TenantContext`, checking the user is still
allowed to see it, and lists the companies for the company switcher.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User

SESSION_KEY = "active_company_id"


@dataclass
class TenantContext:
    """What the current request is scoped to.

    Attributes:
        account: The active account, or None if the user has no access yet.
        company: The active company, or None if the account has none.
        role: The user's role in the active company; ``"admin"`` for an
            account admin without a membership.
        is_account_admin: True if the user administers the active account.
        companies: Companies the user can switch to in the active account.
        accounts: All accounts the user belongs to.
    """

    account: Account | None = None
    company: Company | None = None
    role: str | None = None
    is_account_admin: bool = False
    companies: list[Company] = field(default_factory=list)
    accounts: list[Account] = field(default_factory=list)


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


def resolve(user: User, requested_company_id: int | None) -> TenantContext:
    """Resolve the tenant context for a user.

    Uses the requested company if the user may see it, otherwise the first
    company they can see. Reads are done with the user's own RLS context,
    which shows their account links and memberships across accounts.

    Args:
        user: The signed-in user.
        requested_company_id: Company id stored in the session, if any.

    Returns:
        The resolved context (empty when the user has no account yet).
    """
    with tenant_context(None, user.pk):
        links = list(
            AccountUser.objects.filter(user=user)
            .select_related("account")
            .order_by("account__name")
        )
        accounts = [link.account for link in links]
        preferred_account_id = None
        if requested_company_id:
            m = Membership.objects.filter(user=user, company_id=requested_company_id).first()
            preferred_account_id = m.account_id if m else None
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
    )
