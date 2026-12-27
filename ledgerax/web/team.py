"""Users & access: invite people and choose their role in each company.

A customer admin manages who can sign in to their account. Each user gets a
role per company (one of :class:`~ledgerax.tenancy.models.Membership.Role`) or no access to
that company; customer admins see every company anyway. Users are global, so
an invite for an address that already has a login just adds access.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.db import transaction
from django.http import HttpRequest
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from ledgerax.plans.usage import check_plan_alert
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User
from ledgerax.web.forms import StyledFormMixin

NO_ACCESS = ""
ROLE_CHOICES = [(NO_ACCESS, "No access"), *Membership.Role.choices]


def role_field_name(company: Company) -> str:
    """Name of the role field for a company in :class:`AccessForm`.

    Args:
        company: The company.

    Returns:
        ``role_<id>``.
    """
    return f"role_{company.pk}"


class AccessForm(StyledFormMixin, forms.Form):
    """Customer admin flag plus one role field per company in the account."""

    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    is_admin = forms.BooleanField(
        label="Customer admin",
        required=False,
        help_text="Sees and edits every company, manages users, and can log in as them read-only.",
    )

    def __init__(self, *args: Any, companies: list[Company], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.companies = companies
        for company in companies:
            self.fields[role_field_name(company)] = forms.ChoiceField(
                label=company.name, choices=ROLE_CHOICES, required=False
            )
            self.fields[role_field_name(company)].widget.attrs["class"] = "input"

    def role_fields(self) -> list[forms.BoundField]:
        """Return the bound per-company role fields, in company order.

        Returns:
            One bound field per company.
        """
        return [self[role_field_name(c)] for c in self.companies]

    def roles(self) -> dict[int, str]:
        """Return the chosen role per company id ("" for no access).

        Returns:
            Company id to role.
        """
        return {
            c.pk: self.cleaned_data.get(role_field_name(c)) or NO_ACCESS for c in self.companies
        }


class InviteEmailMixin:
    """Check the e-mail address of someone being invited to ``self.account``."""

    account: Account
    cleaned_data: dict[str, Any]

    def clean_email(self) -> str:
        """Refuse platform admins and people who already have access.

        Returns:
            The lower-cased address.

        Raises:
            ValidationError: If the address can't be invited.
        """
        email = self.cleaned_data["email"].strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        if user is not None and (user.is_staff or user.is_superuser):
            raise forms.ValidationError("This address belongs to a platform admin.")
        if (
            user is not None
            and AccountUser.objects.filter(account=self.account, user=user).exists()
        ):
            raise forms.ValidationError("This person already has access. Edit them instead.")
        return email


class AccountantInviteForm(InviteEmailMixin, StyledFormMixin, forms.Form):
    """Invite an accountant: one level of access for the ticked companies."""

    email = forms.EmailField(label="Accountant's e-mail address")
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    role = forms.ChoiceField(
        label="What may they do?",
        choices=[
            (Membership.Role.ACCOUNTANT_READ.value, "Look only"),
            (Membership.Role.ACCOUNTANT.value, "Look and book"),
        ],
        initial=Membership.Role.ACCOUNTANT_READ.value,
        widget=forms.RadioSelect(attrs={"class": "checkbox rounded-full"}),
    )
    companies = forms.MultipleChoiceField(
        label="Which companies?",
        widget=forms.CheckboxSelectMultiple(attrs={"class": "checkbox"}),
        error_messages={"required": "Tick at least one company."},
    )

    def __init__(
        self, *args: Any, companies: list[Company], account: Account, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.account = account
        field: forms.MultipleChoiceField = self.fields["companies"]  # type: ignore[assignment]
        field.choices = [(str(c.pk), c.name) for c in companies]
        field.initial = [str(c.pk) for c in companies]

    def roles(self) -> dict[int, str]:
        """Return the chosen role for each ticked company.

        Returns:
            Company id to role.
        """
        return {int(pk): self.cleaned_data["role"] for pk in self.cleaned_data["companies"]}


class InviteForm(InviteEmailMixin, AccessForm):
    """Invite someone by e-mail address."""

    email = forms.EmailField(label="E-mail address")
    field_order = ("email", "first_name", "last_name", "is_admin")

    def __init__(self, *args: Any, account: Account, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.account = account


def save_access(account: Account, user: User, is_admin: bool, roles: dict[int, str]) -> None:
    """Store a user's admin flag and company roles in one account.

    Args:
        account: The customer account.
        user: The user.
        is_admin: Whether the user is customer admin.
        roles: Company id to role; "" removes access to that company.
    """
    link, _ = AccountUser.objects.get_or_create(
        account=account, user=user, defaults={"is_admin": is_admin}
    )
    if link.is_admin != is_admin:
        link.is_admin = is_admin
        link.save(update_fields=["is_admin"])
    current = {m.company_id: m for m in Membership.objects.filter(account=account, user=user)}
    for company_id, role in roles.items():
        membership = current.get(company_id)
        if not role:
            if membership is not None:
                membership.delete()
        elif membership is None:
            Membership.objects.create(company_id=company_id, user=user, role=role)
        elif membership.role != role:
            membership.role = role
            membership.save(update_fields=["role"])


def invite_link(request: HttpRequest, user: User) -> str:
    """Build the one-time link where an invited user chooses a password.

    Args:
        request: The current request (for the host name).
        user: The invited user.

    Returns:
        An absolute URL; it stops working once a password is set.
    """
    path = reverse(
        "accept_invite",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    return request.build_absolute_uri(path)


def invite_person(
    request: HttpRequest,
    account: Account,
    data: dict[str, Any],
    roles: dict[int, str],
    *,
    is_admin: bool = False,
) -> str:
    """Create the login if needed, give access and e-mail the invitation.

    Args:
        request: The current request.
        account: The account to give access to.
        data: Cleaned form data with ``email``, ``first_name`` and ``last_name``.
        roles: Company id to role.
        is_admin: Whether the person becomes customer admin.

    Returns:
        The confirmation to show, with the set-password link outside production.
    """
    with transaction.atomic():
        user = User.objects.filter(email__iexact=data["email"]).first()
        if user is None:
            user = User.objects.create_user(
                data["email"], None, first_name=data["first_name"], last_name=data["last_name"]
            )
        save_access(account, user, is_admin, roles)
    link = send_invite(request, account, user)
    check_plan_alert(account)
    text = f"Invitation sent to {user.email}."
    if settings.LEDGERAX_EMAIL_REDIRECT_TO:
        text += f" On {settings.LEDGERAX_ENV} it goes to {settings.LEDGERAX_EMAIL_REDIRECT_TO}."
    if link and settings.LEDGERAX_ENV != "prod":
        text += f" Set-password link: {link}"
    return text


def access_lines(account: Account, user: User) -> list[str]:
    """Describe a user's companies and roles for the invitation e-mail.

    Args:
        account: The account.
        user: The invited user.

    Returns:
        A heading and one line per company, or nothing without memberships.
    """
    rows = Membership.objects.filter(account=account, user=user).select_related("company")
    lines = [
        f"  - {m.company.name}: {m.get_role_display()}" for m in rows.order_by("company__name")
    ]
    return ["Your access:", *lines, ""] if lines else []


def send_invite(request: HttpRequest, account: Account, user: User) -> str | None:
    """E-mail an invitation (staging sends it to the redirect address).

    New users get a link to choose a password; people who already have a
    login are told they now have access.

    Args:
        request: The current request.
        account: The account the user was added to.
        user: The invited user.

    Returns:
        The set-password link for a new user, else None.
    """
    link = None if user.has_usable_password() else invite_link(request, user)
    inviter = request.user.display_name  # type: ignore[union-attr]
    lines = [f"{inviter} gave you access to {account.name} in Ledgerax.", ""]
    lines += access_lines(account, user)
    if link:
        lines += ["Choose your password here (the link works once):", link]
    else:
        lines += ["Sign in with your usual password:", request.build_absolute_uri(reverse("login"))]
    send_mail(
        f"You have access to {account.name} in Ledgerax",
        "\n".join(lines),
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
    )
    return link
