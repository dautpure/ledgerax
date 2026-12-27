"""How much of its plan an account uses, and the 80% alert to the platform admin.

Plan limits are not enforced yet: going over only shows a warning. When an
account reaches 80% of its plan's companies or users, the platform admins get
one e-mail, so they can talk to the customer about upgrading. The alert is
sent again only after usage changes (more users, another company, or a
different plan); the last alert sent is kept on ``Account.plan_alert``.

Accountants are free: someone whose only roles in the account are accountant
roles is counted apart and not held against the user limit. The setting
``LEDGERAX_ACCOUNTANTS_FREE`` switches that off.

The alert is checked after a customer admin adds a user or a company, approves
a join request, or changes plan. A brand-new sign-up on Core starts at 1 of 1
company; that is not an alert.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.core.mail import send_mail

from ledgerax.core.rls import bypass_rls
from ledgerax.plans.models import Plan
from ledgerax.tenancy.models import ACCOUNTANT_ROLES, Account, AccountUser, Company, Membership
from ledgerax.users.models import User

#: Share of a limit that triggers the alert.
ALERT_SHARE = 0.8


@dataclass(frozen=True)
class Usage:
    """Companies and users an account has, against its plan.

    Attributes:
        companies: Companies in the account.
        users: Users with access to the account who count toward the limit.
        max_companies: The plan's company limit, or None for no limit.
        max_users: The plan's user limit, or None for no limit.
        accountants: Accountants with access who don't count toward the limit.
    """

    companies: int
    users: int
    max_companies: int | None
    max_users: int | None
    accountants: int = 0

    def over(self, plan: Plan | None = None) -> list[str]:
        """Describe the limits this usage goes over.

        Args:
            plan: Check against this plan instead of the account's own.

        Returns:
            Sentences such as "3 companies, the plan includes 1".
        """
        max_c = plan.max_companies if plan else self.max_companies
        max_u = plan.max_users if plan else self.max_users
        out = []
        if max_c is not None and self.companies > max_c:
            out.append(f"{self.companies} companies, the plan includes {max_c}")
        if max_u is not None and self.users > max_u:
            out.append(f"{self.users} users, the plan includes {max_u}")
        return out

    def near_limits(self) -> list[str]:
        """List the limits used for 80% or more.

        Returns:
            Sentences such as "users 2 of 2".
        """
        out = []
        for label, used, limit in (
            ("companies", self.companies, self.max_companies),
            ("users", self.users, self.max_users),
        ):
            if limit and used >= ALERT_SHARE * limit:
                out.append(f"{label} {used} of {limit}")
        return out


def free_accountants(account: Account) -> int:
    """Count the people who only have accountant roles in an account.

    A customer admin always counts as a user, and so does someone who also
    has another role in one of the companies.

    Args:
        account: The customer account.

    Returns:
        The number; zero when ``LEDGERAX_ACCOUNTANTS_FREE`` is off.
    """
    if not settings.LEDGERAX_ACCOUNTANTS_FREE:
        return 0
    roles = Membership.objects.filter(account=account)
    return (
        AccountUser.objects.filter(account=account, is_admin=False)
        .filter(user__in=roles.filter(role__in=ACCOUNTANT_ROLES).values("user"))
        .exclude(user__in=roles.exclude(role__in=ACCOUNTANT_ROLES).values("user"))
        .count()
    )


def usage(account: Account) -> Usage:
    """Count an account's companies and users against its plan.

    Must run inside the account's tenant context (or the platform bypass).

    Args:
        account: The customer account.

    Returns:
        The usage.
    """
    plan = account.plan
    accountants = free_accountants(account)
    return Usage(
        companies=Company.objects.filter(account=account).count(),
        users=AccountUser.objects.filter(account=account).count() - accountants,
        max_companies=plan.max_companies if plan else None,
        max_users=plan.max_users if plan else None,
        accountants=accountants,
    )


def check_plan_alert(account: Account) -> bool:
    """E-mail the platform admins when the account reaches 80% of a plan limit.

    Must run inside the account's tenant context.

    Args:
        account: The customer account, just changed.

    Returns:
        True when an alert was sent.
    """
    if account.is_demo:
        return False
    current = usage(account)
    near = current.near_limits()
    key = "; ".join(near)
    plan_name = account.plan.name if account.plan else "no plan"
    if key:
        key = f"{plan_name}: {key}"
    if key == account.plan_alert:
        return False
    with bypass_rls():
        Account.objects.filter(pk=account.pk).update(plan_alert=key)
        to = sorted(
            User.objects.filter(is_staff=True, is_active=True)
            .exclude(email="")
            .values_list("email", flat=True)
        )
    account.plan_alert = key
    if not key or not to:
        return False
    send_mail(
        f"{account.name} uses 80% or more of its {plan_name} plan",
        "\n".join(
            [
                f"Customer account {account.name} is close to or over its plan limits:",
                *[f"  - {line}" for line in near],
                "",
                "Limits are not enforced yet; consider contacting the customer about upgrading.",
            ]
        ),
        settings.DEFAULT_FROM_EMAIL,
        to,
    )
    return True
