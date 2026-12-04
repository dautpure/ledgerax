"""Middleware that scopes every request to one tenant account.

For a signed-in user it resolves the active account and company
(:func:`ledgerax.tenancy.context.resolve`), exposes it as ``request.tenant``
and sets the PostgreSQL RLS context so queries only see that account's rows.
Platform staff get an RLS bypass only inside the admin console. The previous
database context is restored after the response, so pooled connections never
leak one tenant's context into the next request.
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from ledgerax.core import audit
from ledgerax.core.rls import tenant_context
from ledgerax.tenancy.context import SESSION_KEY, TenantContext, resolve


class TenantContextMiddleware:
    """Set ``request.tenant`` and the database RLS context for each request."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Resolve the tenant, run the view inside its RLS context, then restore.

        Args:
            request: The incoming request (after authentication middleware).

        Returns:
            The view's response.
        """
        user = request.user
        tenant = TenantContext()
        token = audit.current_actor.set(
            audit.Actor(user.pk if user.is_authenticated else None, audit.client_ip(request))
        )
        try:
            if not user.is_authenticated:
                request.tenant = tenant  # type: ignore[attr-defined]
                with tenant_context(None, None):
                    return self.get_response(request)
            tenant = resolve(user, request.session.get(SESSION_KEY))  # type: ignore[arg-type]
            request.tenant = tenant  # type: ignore[attr-defined]
            admin_prefix = "/" + getattr(settings, "ADMIN_URL", "admin/")
            bypass = bool(user.is_staff and request.path.startswith(admin_prefix))
            account_id = tenant.account.pk if tenant.account else None
            with tenant_context(account_id, user.pk, bypass=bypass):
                return self.get_response(request)
        finally:
            audit.current_actor.reset(token)
