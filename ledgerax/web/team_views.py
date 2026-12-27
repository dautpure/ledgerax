"""Users & access screens for customer admins.

Only customer admins of the active account can open these screens. They list
the account's users, invite new ones, set the role per company, remove
access, and start a read-only "log in as" session for one of their users.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.signup.models import JoinRequest
from ledgerax.tenancy import impersonation
from ledgerax.tenancy.models import AccountUser, Company, Membership
from ledgerax.web.access import shell
from ledgerax.web.team import (
    AccessForm,
    AccountantInviteForm,
    InviteForm,
    invite_person,
    role_field_name,
    save_access,
)


def customer_admin_view(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Allow a view only for customer admins of the active account.

    Args:
        view: The view to wrap.

    Returns:
        The wrapped view.
    """

    @login_required
    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        """Check the user is customer admin, then run the view.

        Raises:
            PermissionDenied: For anyone else.
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        if tenant.account is None or not tenant.is_account_admin:
            raise PermissionDenied("Only customer admins can manage users.")
        return view(request, *args, **kwargs)

    return wrapped


def _account_companies(request: HttpRequest) -> list[Company]:
    """All companies in the active account, by name.

    Args:
        request: The current request.

    Returns:
        The companies.
    """
    return list(Company.objects.filter(account=request.tenant.account).order_by("name"))  # type: ignore[attr-defined]


@customer_admin_view
def users(request: HttpRequest) -> HttpResponse:
    """List everyone with access to the account and their roles.

    Args:
        request: The current request.

    Returns:
        The Users & access page.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    links = list(
        AccountUser.objects.filter(account=account).select_related("user").order_by("user__email")
    )
    roles: dict[int, list[Membership]] = {}
    for m in (
        Membership.objects.filter(account=account)
        .select_related("company")
        .order_by("company__name")
    ):
        roles.setdefault(m.user_id, []).append(m)
    rows = [(link, roles.get(link.user_id, [])) for link in links]
    requests = list(
        JoinRequest.objects.filter(account=account, status=JoinRequest.Status.PENDING)
        .select_related("user", "company")
        .order_by("created_at")
    )
    return shell(request, "web/users.html", {"rows": rows, "join_requests": requests}, "users")


@customer_admin_view
def user_invite(request: HttpRequest) -> HttpResponse:
    """Invite someone and choose their role in each company.

    Args:
        request: GET for the form, POST to send the invitation.

    Returns:
        The form, or a redirect to the user list.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    form = InviteForm(request.POST or None, companies=_account_companies(request), account=account)
    if request.method == "POST" and form.is_valid():
        text = invite_person(
            request,
            account,
            form.cleaned_data,
            form.roles(),
            is_admin=form.cleaned_data["is_admin"],
        )
        messages.success(request, text)
        return redirect("web:users")
    return shell(request, "web/user_form.html", {"form": form, "member": None}, "users")


@customer_admin_view
def accountant_invite(request: HttpRequest) -> HttpResponse:
    """Invite an accountant, read-only unless the customer admin chooses otherwise.

    Args:
        request: GET for the form, POST to send the invitation.

    Returns:
        The form, or a redirect to the user list.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    form = AccountantInviteForm(
        request.POST or None, companies=_account_companies(request), account=account
    )
    if request.method == "POST" and form.is_valid():
        messages.success(request, invite_person(request, account, form.cleaned_data, form.roles()))
        return redirect("web:users")
    context = {"form": form, "accountants_free": settings.LEDGERAX_ACCOUNTANTS_FREE}
    return shell(request, "web/accountant_form.html", context, "users")


@customer_admin_view
def user_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Change a user's admin flag and company roles.

    Args:
        request: GET for the form, POST to save.
        pk: The user id.

    Returns:
        The form, or a redirect to the user list.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    link = get_object_or_404(AccountUser.objects.select_related("user"), account=account, user=pk)
    companies = _account_companies(request)
    current = dict(
        Membership.objects.filter(account=account, user=link.user).values_list("company_id", "role")
    )
    initial: dict[str, Any] = {
        "first_name": link.user.first_name,
        "last_name": link.user.last_name,
        "is_admin": link.is_admin,
        **{role_field_name(c): current.get(c.pk, "") for c in companies},
    }
    form = AccessForm(request.POST or None, initial=initial, companies=companies)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        others = AccountUser.objects.filter(account=account, is_admin=True).exclude(pk=link.pk)
        if link.is_admin and not data["is_admin"] and not others.exists():
            form.add_error("is_admin", "The account needs at least one customer admin.")
        else:
            with transaction.atomic():
                save_access(account, link.user, data["is_admin"], form.roles())
                link.user.first_name = data["first_name"]
                link.user.last_name = data["last_name"]
                link.user.save(update_fields=["first_name", "last_name"])
            messages.success(request, f"Access for {link.user.email} saved.")
            return redirect("web:users")
    return shell(request, "web/user_form.html", {"form": form, "member": link}, "users")


@customer_admin_view
@require_POST
def user_remove(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove a user's access to the account (their login stays for other accounts).

    Args:
        request: POST from a customer admin.
        pk: The user id.

    Returns:
        A redirect to the user list.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    link = get_object_or_404(AccountUser.objects.select_related("user"), account=account, user=pk)
    if link.user_id == request.user.pk:
        messages.error(request, "You can't remove yourself.")
        return redirect("web:users")
    with transaction.atomic():
        for m in Membership.objects.filter(account=account, user=link.user):
            m.delete()
        link.delete()
    messages.success(request, f"{link.user.email} no longer has access to {account.name}.")
    return redirect("web:users")


@customer_admin_view
@require_POST
def user_login_as(request: HttpRequest, pk: int) -> HttpResponse:
    """Start a read-only session as one of the account's users.

    Args:
        request: POST from a customer admin.
        pk: The user id.

    Returns:
        A redirect to the dashboard, now seen as that user.
    """
    account = request.tenant.account  # type: ignore[attr-defined]
    link = get_object_or_404(AccountUser.objects.select_related("user"), account=account, user=pk)
    impersonation.start(request, link.user, account.pk)
    return redirect("web:dashboard")
