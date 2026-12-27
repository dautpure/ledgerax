"""Middleware that scopes every request to one tenant account.

For a signed-in user it resolves the active account and company
(:func:`ledgerax.tenancy.context.resolve`), exposes it as ``request.tenant``
and sets the PostgreSQL RLS context so queries only see that account's rows.

Platform admins (staff users) work only in the platform area, which runs with
the RLS bypass. Anywhere else they are sent back to the platform area, unless
a read-only "log in as" session is active (see
:mod:`ledgerax.tenancy.impersonation`); then the request runs as the target
user, pinned to one account when a customer admin started it.

The previous database context is restored after the response, so pooled
connections never leak one tenant's context into the next request.
"""

from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect

from ledgerax.core import audit
from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.context import TenantContext, company_session_key, resolve
from ledgerax.tenancy.impersonation import is_platform_path

#: Paths a platform admin may use outside the platform area.
_PLATFORM_USER_PATHS = ("/static/", "/oidc/", "/logout/", "/login/", "/healthz", "/offer/")


class TenantContextMiddleware:
    """Set ``request.tenant`` and the database RLS context for each request."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Resolve the tenant, run the view inside its RLS context, then restore.

        Args:
            request: The incoming request (after the impersonation middleware).

        Returns:
            The view's response, or a redirect to the platform area for a
            platform admin on a customer screen.
        """
        user = request.user
        real = getattr(request, "real_user", user)
        login_as = getattr(request, "login_as", None)
        tenant = TenantContext()
        token = audit.current_actor.set(
            audit.Actor(real.pk if real.is_authenticated else None, audit.client_ip(request))
        )
        try:
            if not user.is_authenticated:
                request.tenant = tenant  # type: ignore[attr-defined]
                with tenant_context(None, None):
                    return self.get_response(request)
            on_platform = is_platform_path(request.path)
            if on_platform or user.is_staff:
                request.tenant = tenant  # type: ignore[attr-defined]
                if not on_platform and not request.path.startswith(_PLATFORM_USER_PATHS):
                    return redirect("admin:index")
                with tenant_context(None, user.pk, bypass=bool(on_platform and user.is_staff)):
                    return self.get_response(request)
            tenant = resolve(
                user,  # type: ignore[arg-type]
                request.session.get(company_session_key(request)),
                account_id=login_as.account_id if login_as else None,
            )
            request.tenant = tenant  # type: ignore[attr-defined]
            account_id = tenant.account.pk if tenant.account else None
            with tenant_context(account_id, user.pk):
                return self.get_response(request)
        finally:
            audit.current_actor.reset(token)
