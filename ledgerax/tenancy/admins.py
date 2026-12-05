"""Customer admin logins: one ``admin@<account name>.com`` user per account.

Every customer account has a customer admin who signs in as
``admin@<account name>.com``, with the account name lower-cased and stripped
of spaces and punctuation (``David Group`` becomes ``admin@davidgroup.com``).
A trailing ``(demo)`` is left out. If that address is already taken by a user
outside the account, a number is added (``admin@davidgroup2.com``).
"""

from __future__ import annotations

import re

from django.utils.text import slugify

from ledgerax.tenancy.models import Account, AccountUser
from ledgerax.users.models import User


def admin_email_base(account_name: str) -> str:
    """Return the domain part used for an account's admin address.

    Args:
        account_name: The account's display name.

    Returns:
        Lower-case letters and digits only, e.g. ``davidgroup``.
    """
    name = re.sub(r"\(demo\)\s*$", "", account_name, flags=re.IGNORECASE)
    return slugify(name).replace("-", "")[:60] or "account"


def customer_admin_email(account: Account) -> str:
    """Pick the customer admin address for an account.

    Args:
        account: The customer account.

    Returns:
        ``admin@<name>.com``, or with a number added when another account's
        user already has that address.
    """
    base = admin_email_base(account.name)
    n = 1
    while True:
        email = f"admin@{base}{n if n > 1 else ''}.com"
        user = User.objects.filter(email__iexact=email).first()
        if user is None or AccountUser.objects.filter(account=account, user=user).exists():
            return email
        n += 1


def ensure_customer_admin(account: Account, *, password: str | None = None) -> User:
    """Make sure the account has its ``admin@<name>.com`` customer admin.

    Creates the user when needed (flagged ``is_demo`` for demo accounts so
    ``purge_demo`` removes it) and links it to the account as admin. Without
    a password the user cannot sign in until the platform admin sets one.
    Must run with the account's RLS context or the platform bypass.

    Args:
        account: The customer account.
        password: Optional password for a newly created user.

    Returns:
        The customer admin user.
    """
    email = customer_admin_email(account)
    user = User.objects.filter(email__iexact=email).first()
    if user is None:
        user = User.objects.create_user(
            email,
            password,
            first_name="Admin",
            last_name=account.name[:150],
            is_demo=account.is_demo,
        )
    link, _ = AccountUser.objects.get_or_create(
        account=account, user=user, defaults={"is_admin": True}
    )
    if not link.is_admin:
        link.is_admin = True
        link.save(update_fields=["is_admin"])
    return user
