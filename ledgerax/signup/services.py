"""Self sign-up: find the customer behind a KvK number, start accounts, handle join requests.

The flow is:

1. :func:`register` stores the form as an inactive user plus a
   :class:`~ledgerax.signup.models.Signup` and mails a confirmation link.
2. :func:`confirm` runs when the link is used. A new KvK number starts a new
   customer account on the default plan with the person as customer admin. A
   KvK number that already belongs to a company creates a
   :class:`~ledgerax.signup.models.JoinRequest` and mails that account's
   customer admins.
3. :func:`approve` or :func:`reject` records the customer admin's decision;
   approval gives access to the companies the admin picked.

Finding a company by KvK number has to look across all customers, so that one
lookup (and creating the new account row) runs with the RLS bypass; this is
platform work done before the person belongs to any account.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from django.conf import settings
from django.core import signing
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from ledgerax.books.chart import ensure_chart
from ledgerax.books.tax import ensure_tax_rates
from ledgerax.core.rls import bypass_rls, tenant_context
from ledgerax.plans.models import default_plan
from ledgerax.signup.models import JoinRequest, Signup
from ledgerax.tenancy.admins import customer_admins
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User
from ledgerax.web.team import save_access

#: Salt for the e-mail confirmation token.
TOKEN_SALT = "ledgerax.signup.confirm"  # noqa: S105 (a signing namespace, not a secret)
#: How long a confirmation link works, in seconds (3 days).
TOKEN_MAX_AGE = 3 * 24 * 3600


@dataclass(frozen=True)
class KvkMatch:
    """A company on the platform that has a given KvK number.

    Attributes:
        account_id: The customer account the company belongs to.
        company_id: The company.
        company_name: The company's name, shown to the person who typed it.
    """

    account_id: int
    company_id: int
    company_name: str


def find_company_by_kvk(kvk_number: str) -> KvkMatch | None:
    """Find the company that already uses a KvK number, across all customers.

    Real customers win over demo accounts; among those, the oldest company.

    Args:
        kvk_number: Eight digits.

    Returns:
        The match, or None when the number is new to Ledgerax.
    """
    with bypass_rls():
        company = (
            Company.objects.filter(kvk_number=kvk_number)
            .select_related("account")
            .order_by("account__is_demo", "created_at", "pk")
            .first()
        )
    if company is None:
        return None
    return KvkMatch(company.account_id, company.pk, company.name)


def make_token(signup: Signup) -> str:
    """Sign a sign-up id for the confirmation link.

    Args:
        signup: The sign-up.

    Returns:
        A URL-safe token.
    """
    return signing.dumps(signup.pk, salt=TOKEN_SALT)


def signup_from_token(token: str) -> Signup | None:
    """Find the sign-up a confirmation link belongs to.

    Args:
        token: The token from the link.

    Returns:
        The sign-up, or None when the link is wrong, expired or already used.
    """
    try:
        pk = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    signup = Signup.objects.filter(pk=pk).select_related("user").first()
    if signup is None or signup.status != Signup.Status.PENDING_EMAIL:
        return None
    return signup


def register(
    *,
    email: str,
    password: str,
    first_name: str,
    last_name: str,
    kvk_number: str,
    company_name: str = "",
    legal_form: str = Company.LegalForm.BV,
) -> Signup:
    """Store a sign-up as an inactive user until the e-mail address is confirmed.

    An earlier unconfirmed sign-up for the same address is replaced, so a
    person who lost the first e-mail can simply sign up again.

    Args:
        email: Sign-in address.
        password: Raw password (already validated).
        first_name: First name.
        last_name: Last name.
        kvk_number: Eight-digit KvK number.
        company_name: Name of the company, for a new KvK number.
        legal_form: Legal form of that company.

    Returns:
        The new sign-up.
    """
    with transaction.atomic():
        old = User.objects.filter(
            email__iexact=email, is_active=False, signup__status=Signup.Status.PENDING_EMAIL
        ).first()
        if old is not None:
            old.delete()
        user = User.objects.create_user(
            email, password, first_name=first_name, last_name=last_name, is_active=False
        )
        return Signup.objects.create(
            user=user,
            kvk_number=kvk_number,
            company_name=company_name,
            legal_form=legal_form,
        )


def send_confirmation(signup: Signup, link: str) -> None:
    """E-mail the confirmation link (staging sends it to the redirect address).

    Args:
        signup: The sign-up.
        link: Absolute URL of the confirmation page.
    """
    send_mail(
        "Confirm your e-mail address for Ledgerax",
        "\n".join(
            [
                f"Hello {signup.user.first_name or signup.user.email},",
                "",
                "Please confirm your e-mail address to finish signing up for Ledgerax:",
                link,
                "",
                "The link works for 3 days. If you didn't sign up, you can ignore this e-mail.",
            ]
        ),
        settings.DEFAULT_FROM_EMAIL,
        [signup.user.email],
    )


@dataclass(frozen=True)
class ConfirmResult:
    """What happened when a sign-up was confirmed.

    Attributes:
        signup: The sign-up.
        account: The new account, when one was started.
        join_request: The request to join, when the KvK number was known.
        company_name: The company the person started or asked to join.
    """

    signup: Signup
    account: Account | None
    join_request: JoinRequest | None
    company_name: str


def confirm(signup: Signup) -> ConfirmResult:
    """Activate the user and start their account or their request to join.

    Args:
        signup: A sign-up waiting for e-mail confirmation.

    Returns:
        What was created.
    """
    user = signup.user
    match = find_company_by_kvk(signup.kvk_number)
    with transaction.atomic():
        user.is_active = True
        user.save(update_fields=["is_active"])
        signup.confirmed_at = timezone.now()
        if match is None:
            account, company = _start_account(signup)
            signup.status = Signup.Status.NEW_ACCOUNT
            signup.save(update_fields=["status", "confirmed_at"])
            return ConfirmResult(signup, account, None, company.name)
        with tenant_context(match.account_id, user.pk):
            request = JoinRequest.objects.create(
                account_id=match.account_id, user=user, company_id=match.company_id
            )
        signup.status = Signup.Status.JOIN_REQUESTED
        signup.save(update_fields=["status", "confirmed_at"])
    return ConfirmResult(signup, None, request, match.company_name)


def _start_account(signup: Signup) -> tuple[Account, Company]:
    """Create a customer account on the default plan with the person as admin.

    Args:
        signup: The confirmed sign-up.

    Returns:
        The new account and its first company.
    """
    name = signup.company_name or f"KvK {signup.kvk_number}"
    with bypass_rls():
        account = Account.objects.create(name=name, plan=default_plan())
    with tenant_context(account.pk, signup.user_id):
        company = Company.objects.create(
            account=account,
            name=name,
            legal_form=signup.legal_form,
            kvk_number=signup.kvk_number,
            email=signup.user.email,
        )
        AccountUser.objects.create(account=account, user=signup.user, is_admin=True)
        Membership.objects.create(company=company, user=signup.user, role=Membership.Role.OWNER)
        ensure_chart(company)
        ensure_tax_rates(company)
    return account, company


def admin_recipients(request: JoinRequest) -> list[str]:
    """E-mail addresses that hear about a join request.

    The account's customer admins; owners of the requested company when the
    account has no customer admin yet.

    Args:
        request: The join request (read inside its account's context).

    Returns:
        Addresses, sorted.
    """
    emails = {link.user.email for link in customer_admins(request.account)}
    if not emails:
        emails = set(
            Membership.objects.filter(
                company=request.company, role=Membership.Role.OWNER
            ).values_list("user__email", flat=True)
        )
    return sorted(emails)


def notify_admins(request: JoinRequest, link: str) -> list[str]:
    """E-mail the customer admins that someone asks to join.

    Args:
        request: The join request (read inside its account's context).
        link: Absolute URL of the review page.

    Returns:
        The addresses mailed.
    """
    to = admin_recipients(request)
    if to:
        person = request.user
        send_mail(
            f"{person.display_name} asks to join {request.company.name} in Ledgerax",
            "\n".join(
                [
                    f"{person.display_name} ({person.email}) signed up for Ledgerax with the "
                    f"KvK number of {request.company.name} ({request.company.kvk_number}).",
                    "",
                    "You can approve or reject the request, and choose which companies they "
                    "may see:",
                    link,
                    "",
                    "They can't see anything until you approve.",
                ]
            ),
            settings.DEFAULT_FROM_EMAIL,
            to,
        )
    return to


class DecisionError(ValueError):
    """Raised when a join request can't be decided as asked."""


def approve(request: JoinRequest, by: User, company_ids: Iterable[int], role: str) -> list[Company]:
    """Approve a join request and give access to the chosen companies.

    Must run inside the account's tenant context.

    Args:
        request: A pending join request.
        by: The customer admin deciding.
        company_ids: Companies in the same account the person may see.
        role: Their role in each of those companies.

    Returns:
        The companies the person now has access to.

    Raises:
        DecisionError: If the request was already decided, no company was
            picked, or a company is not in the account.
    """
    if request.status != JoinRequest.Status.PENDING:
        raise DecisionError("This request was already decided.")
    if role not in Membership.Role.values:
        raise DecisionError("Choose a role.")
    ids = set(company_ids)
    companies = list(Company.objects.filter(account=request.account, pk__in=ids).order_by("name"))
    if not companies or len(companies) != len(ids):
        raise DecisionError("Pick at least one company in your account.")
    with transaction.atomic():
        existing = dict(
            Membership.objects.filter(account=request.account, user=request.user).values_list(
                "company_id", "role"
            )
        )
        link = AccountUser.objects.filter(account=request.account, user=request.user).first()
        roles = {**existing, **{c.pk: role for c in companies}}
        save_access(request.account, request.user, bool(link and link.is_admin), roles)
        request.status = JoinRequest.Status.APPROVED
        request.decided_by = by
        request.decided_at = timezone.now()
        request.save(update_fields=["status", "decided_by", "decided_at"])
    return companies


def reject(request: JoinRequest, by: User) -> None:
    """Reject a join request. The person keeps their login but sees nothing.

    Args:
        request: A pending join request.
        by: The customer admin deciding.

    Raises:
        DecisionError: If the request was already decided.
    """
    if request.status != JoinRequest.Status.PENDING:
        raise DecisionError("This request was already decided.")
    request.status = JoinRequest.Status.REJECTED
    request.decided_by = by
    request.decided_at = timezone.now()
    request.save(update_fields=["status", "decided_by", "decided_at"])


def notify_decision(request: JoinRequest, companies: list[Company], sign_in_url: str) -> None:
    """Tell the person what the customer admin decided.

    Args:
        request: The decided request.
        companies: Companies they now see (empty when rejected).
        sign_in_url: Absolute URL of the sign-in page.
    """
    user = request.user
    if request.status == JoinRequest.Status.APPROVED:
        subject = f"You now have access to {request.account.name} in Ledgerax"
        body = [
            f"Hello {user.first_name or user.email},",
            "",
            "Your request was approved. You can now work in:",
            *[f"  - {c.name}" for c in companies],
            "",
            f"Sign in here: {sign_in_url}",
        ]
    else:
        subject = "Your request to join in Ledgerax"
        body = [
            f"Hello {user.first_name or user.email},",
            "",
            f"The administrator of {request.company.name} did not approve your request. "
            "If you think this is a mistake, please contact them directly.",
        ]
    send_mail(subject, "\n".join(body), settings.DEFAULT_FROM_EMAIL, [user.email])


def user_limit_warning(account: Account, extra_users: int = 1) -> str | None:
    """Warn when adding users would go over the account's plan (not enforced).

    Args:
        account: The customer account.
        extra_users: Users about to be added.

    Returns:
        A sentence for the screen, or None when within the plan.
    """
    plan = account.plan
    if plan is None or plan.max_users is None:
        return None
    count = AccountUser.objects.filter(account=account).count()
    if count + extra_users <= plan.max_users:
        return None
    return (
        f"Your {plan.name} plan includes {plan.max_users} users and you have {count}. "
        "Approving goes over the plan; for now that is allowed."
    )
