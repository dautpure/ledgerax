"""Customer admins: which of an account's own users manages the account.

The customer admin is one of the account's existing users, marked with
``AccountUser.is_admin``; no extra login is created (customers pay per
user). The platform admin chooses or changes it on the platform's "Log in
as" account page, and a customer admin can hand the role on under Users &
access. An account keeps at least one customer admin once it has one.
"""

from __future__ import annotations

from django.db import transaction
from django.db.models import Count, Q

from ledgerax.tenancy.models import Account, AccountUser


class LastAdminError(ValueError):
    """Raised when a change would leave an account without a customer admin."""


def customer_admins(account: Account) -> list[AccountUser]:
    """List the account's customer admins.

    Args:
        account: The customer account.

    Returns:
        Account links with ``is_admin`` set, by e-mail address.
    """
    return list(
        AccountUser.objects.filter(account=account, is_admin=True)
        .select_related("user")
        .order_by("user__email")
    )


def admin_candidate(account: Account, *, exclude: set[int] | None = None) -> AccountUser | None:
    """Suggest the user who should become customer admin.

    Prefers the user who owns the most companies, then the one with the most
    company roles, then the earliest to join.

    Args:
        account: The customer account.
        exclude: User ids that must not be picked.

    Returns:
        An account link, or None when the account has no (other) users.
    """
    links = AccountUser.objects.filter(account=account, user__is_active=True).exclude(
        user_id__in=exclude or set()
    )
    owner = Q(user__memberships__account=account, user__memberships__role="owner")
    return (
        links.annotate(
            owns=Count("user__memberships", filter=owner),
            roles=Count("user__memberships", filter=Q(user__memberships__account=account)),
        )
        .order_by("-owns", "-roles", "joined_at", "pk")
        .first()
    )


def set_customer_admin(account: Account, link: AccountUser, is_admin: bool) -> None:
    """Make a user customer admin of the account, or take the role away.

    Args:
        account: The customer account.
        link: The user's link to that account.
        is_admin: True to make them customer admin, False to remove it.

    Raises:
        LastAdminError: If removing it would leave the account without one.
        ValueError: If the link belongs to another account.
    """
    if link.account_id != account.pk:
        raise ValueError("That user is not part of this account.")
    with transaction.atomic():
        others = AccountUser.objects.filter(account=account, is_admin=True).exclude(pk=link.pk)
        if link.is_admin and not is_admin and not others.exists():
            raise LastAdminError("The account needs at least one customer admin.")
        if link.is_admin != is_admin:
            link.is_admin = is_admin
            link.save(update_fields=["is_admin"])  # recorded by the audit signals
