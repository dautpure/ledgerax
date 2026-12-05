"""Read-only "log in as" sessions for support.

Two kinds of people may look at the app as another user:

* the **platform admin** (a staff user), as any customer user, while
  ``LEDGERAX_PLATFORM_LOGIN_AS`` is on (it is off in production by default);
* a **customer admin**, as any user of their own account. The session is
  pinned to that account, so a user who also belongs to another customer
  never exposes that customer's data.

A session is stored in the Django session under :data:`SESSION_KEY`.
:class:`ImpersonationMiddleware` re-checks it on every request, swaps
``request.user`` for the target user (outside the platform area) and keeps
the real person in ``request.real_user``. Every write is refused twice over:
requests other than GET/HEAD/OPTIONS are rejected (except stopping the
session, switching company and signing out), and any ORM save or delete
during the request raises :class:`ReadOnlySessionError`. Starting and
stopping is recorded in the activity log of the account(s) involved.
"""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models.signals import pre_delete, pre_save
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from ledgerax.core import audit
from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.context import LOGIN_AS_SESSION_KEY
from ledgerax.tenancy.models import AccountUser
from ledgerax.users.models import User

#: Session key holding ``{"user": target id, "by": real user id, "account": id or None}``.
SESSION_KEY = "ledgerax_login_as"
#: Session key for the active company inside a read-only session, kept apart
#: from the real user's own choice.
COMPANY_KEY = LOGIN_AS_SESSION_KEY

PLATFORM = "platform"
CUSTOMER = "customer"

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: True while a read-only session's request runs; makes ORM writes fail.
read_only: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "ledgerax_read_only", default=False
)


@contextmanager
def system_setup() -> Iterator[None]:
    """Let Ledgerax create a company's standard set-up during a read-only session.

    Screens create the default chart of accounts and tax rates the first
    time a company opens them. That is system set-up, not a change by the
    person, so it may run while a read-only session looks at the screen.

    Yields:
        Nothing; the write guard is lifted inside the block.
    """
    token = read_only.set(False)
    try:
        yield
    finally:
        read_only.reset(token)


class ReadOnlySessionError(PermissionDenied):
    """Raised when something tries to write during a read-only session."""


@dataclass(frozen=True)
class LoginAs:
    """An active read-only session.

    Attributes:
        real_user: The person who started it.
        target: The user whose view is shown.
        account_id: The customer account the session is pinned to; None for
            a platform admin, who sees every account of the target user.
    """

    real_user: User
    target: User
    account_id: int | None

    @property
    def kind(self) -> str:
        """``"platform"`` for platform support, ``"customer"`` for a customer admin."""
        return PLATFORM if self.account_id is None else CUSTOMER


def platform_login_as_enabled() -> bool:
    """Whether platform admins may start read-only sessions here.

    Returns:
        The ``LEDGERAX_PLATFORM_LOGIN_AS`` setting.
    """
    return bool(getattr(settings, "LEDGERAX_PLATFORM_LOGIN_AS", False))


def platform_prefix() -> str:
    """Return the URL path prefix of the platform area, e.g. ``/platform/``.

    Returns:
        The prefix with leading and trailing slashes.
    """
    return "/" + settings.PLATFORM_URL


def is_platform_path(path: str) -> bool:
    """Whether a request path belongs to the platform area.

    Args:
        path: ``request.path``.

    Returns:
        True for paths under :func:`platform_prefix`.
    """
    return path.startswith(platform_prefix())


def is_customer_user(user: User) -> bool:
    """Whether a user is a customer user (not a platform admin).

    Args:
        user: Any user.

    Returns:
        True when the user is active and neither staff nor superuser.
    """
    return bool(user.is_active and not user.is_staff and not user.is_superuser)


def target_accounts(target: User, account_id: int | None) -> list[int]:
    """List the accounts a session can show.

    Args:
        target: The user being viewed.
        account_id: The pinned account, if any.

    Returns:
        Account ids, for audit records.
    """
    if account_id is not None:
        return [account_id]
    with tenant_context(None, target.pk):
        return list(
            AccountUser.objects.filter(user=target)
            .order_by("account_id")
            .values_list("account_id", flat=True)
        )


def may_start(real: User, target: User, account_id: int | None) -> bool:
    """Check whether ``real`` may look at the app as ``target``.

    Args:
        real: The person asking.
        target: The user to view as.
        account_id: None for platform support, else the customer admin's account.

    Returns:
        True when allowed.
    """
    if not (real.is_active and is_customer_user(target)) or real.pk == target.pk:
        return False
    if account_id is None:
        return bool(real.is_staff and platform_login_as_enabled())
    if real.is_staff:
        return False
    with tenant_context(account_id, real.pk):
        admin = AccountUser.objects.filter(account_id=account_id, user=real, is_admin=True)
        member = AccountUser.objects.filter(account_id=account_id, user=target)
        return admin.exists() and member.exists()


def _record(session: LoginAs, action: str, verb: str) -> None:
    """Write start/stop events to every account the session shows.

    Args:
        session: The session.
        action: Audit action, e.g. ``login_as.start``.
        verb: "started" or "ended", for the summary.
    """
    who = "Platform support" if session.kind == PLATFORM else "Customer admin"
    summary = (
        f"{who} {session.real_user.email} {verb} a read-only session as {session.target.email}"
    )
    actor = audit.Actor(session.real_user.pk, audit.current_actor.get().ip_address)
    changes = {"user_id": session.target.pk, "by_user_id": session.real_user.pk}
    if session.kind == PLATFORM:
        audit.record(action, summary=summary, changes=changes, actor=actor)
    for account_id in target_accounts(session.target, session.account_id):
        with tenant_context(account_id, session.real_user.pk):
            audit.record(
                action, account_id=account_id, summary=summary, changes=changes, actor=actor
            )


def start(request: HttpRequest, target: User, account_id: int | None) -> LoginAs:
    """Start a read-only session as ``target`` and record it.

    Args:
        request: The current request; ``request.real_user`` is the person.
        target: The user to view as.
        account_id: None for platform support, else the customer admin's account.

    Returns:
        The new session.

    Raises:
        PermissionDenied: If the person may not view as that user.
    """
    real = getattr(request, "real_user", request.user)
    if not may_start(real, target, account_id):  # type: ignore[arg-type]
        raise PermissionDenied("You can't log in as that user.")
    session = LoginAs(real_user=real, target=target, account_id=account_id)  # type: ignore[arg-type]
    request.session[SESSION_KEY] = {"user": target.pk, "by": real.pk, "account": account_id}
    request.session.pop(COMPANY_KEY, None)
    _record(session, "login_as.start", "started")
    return session


def stop(request: HttpRequest) -> LoginAs | None:
    """End the read-only session, if any, and record it.

    Args:
        request: The current request.

    Returns:
        The session that ended, or None if there was none.
    """
    session: LoginAs | None = getattr(request, "login_as", None)
    request.session.pop(SESSION_KEY, None)
    request.session.pop(COMPANY_KEY, None)
    if session is not None:
        _record(session, "login_as.stop", "ended")
        request.user = session.real_user
    return session


def load(real: User, data: Any) -> LoginAs | None:
    """Turn stored session data back into a :class:`LoginAs`, re-checking access.

    Args:
        real: The signed-in person.
        data: The value stored under :data:`SESSION_KEY`.

    Returns:
        The session, or None if it is malformed or no longer allowed.
    """
    if not isinstance(data, dict) or data.get("by") != real.pk:
        return None
    target = User.objects.filter(pk=data.get("user") or 0).first()
    account_id = data.get("account")
    if target is None or not may_start(real, target, account_id):
        return None
    return LoginAs(real_user=real, target=target, account_id=account_id)


def _allowed_while_read_only(path: str) -> bool:
    """Whether a POST to ``path`` is allowed during a read-only session.

    Args:
        path: ``request.path``.

    Returns:
        True for stopping the session, switching company and signing out.
    """
    return path in {reverse("login_as_stop"), reverse("web:switch_company"), reverse("logout")}


def _refuse(request: HttpRequest) -> HttpResponse:
    """Answer a write attempt during a read-only session.

    Args:
        request: The refused request.

    Returns:
        403 for HTMX requests; otherwise a redirect back with an error message.
    """
    text = "This is a read-only session: nothing can be changed."
    if getattr(request, "htmx", False):
        return HttpResponse(text, status=403)
    messages.error(request, text)
    back = request.META.get("HTTP_REFERER", "")
    if back and url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        return redirect(back)
    return redirect(request.path)


def _guard(sender: Any, **kwargs: Any) -> None:
    """Signal handler: refuse ORM writes during a read-only session.

    Args:
        sender: The model class being saved or deleted.
        **kwargs: Signal arguments (ignored).

    Raises:
        ReadOnlySessionError: While a read-only session's request runs.
    """
    if read_only.get() and sender._meta.label != "sessions.Session":
        raise ReadOnlySessionError("This is a read-only session: nothing can be changed.")


def connect_signals() -> None:
    """Connect the write guard to every model. Called once from ``TenancyConfig.ready``."""
    pre_save.connect(_guard, dispatch_uid="ledgerax-read-only-save")
    pre_delete.connect(_guard, dispatch_uid="ledgerax-read-only-delete")


class ImpersonationMiddleware:
    """Apply a read-only "log in as" session to each request.

    Sets ``request.real_user`` (always) and ``request.login_as`` (the
    :class:`LoginAs`, or None). Outside the platform area ``request.user``
    becomes the target user and writes are refused.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Load and check the session, then run the view as the target user.

        Args:
            request: The incoming request (after authentication middleware).

        Returns:
            The view's response, or a refusal for a write attempt.
        """
        request.real_user = request.user  # type: ignore[attr-defined]
        request.login_as = None  # type: ignore[attr-defined]
        data = request.session.get(SESSION_KEY) if request.user.is_authenticated else None
        if data is None:
            return self.get_response(request)
        session = load(request.user, data)  # type: ignore[arg-type]
        if session is None:
            request.session.pop(SESSION_KEY, None)
            request.session.pop(COMPANY_KEY, None)
            return self.get_response(request)
        request.login_as = session  # type: ignore[attr-defined]
        if is_platform_path(request.path):
            return self.get_response(request)
        request.user = session.target
        if request.method not in _SAFE_METHODS and not _allowed_while_read_only(request.path):
            return _refuse(request)
        token = read_only.set(request.method in _SAFE_METHODS)
        try:
            return self.get_response(request)
        finally:
            read_only.reset(token)
