"""Access rules shared by every module screen.

Module views are wrapped in :func:`company_view`: the user must be signed in
and have an active company, and only roles that may write can send POST
requests. Read-only users and accountants with a read-only role can look but
not change anything.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from ledgerax.modules.rules import CompanyModules, modules_for
from ledgerax.web.navigation import navigation_for

#: Roles allowed to create and change bookkeeping data.
WRITE_ROLES = frozenset({"owner", "member", "accountant", "admin"})


def can_write(request: HttpRequest) -> bool:
    """Whether the signed-in user may change data in the active company.

    Args:
        request: The current request (``request.tenant`` set by the middleware).

    Returns:
        True for owners, members, accountants and customer admins; always
        False during a read-only "log in as" session.
    """
    if getattr(request, "login_as", None):
        return False
    tenant = getattr(request, "tenant", None)
    return bool(tenant and tenant.company and tenant.role in WRITE_ROLES)


def may_write_in(request: HttpRequest, company_id: int) -> bool:
    """Whether the signed-in user may change data in a given company, active or not.

    Used by group-wide screens, where the user acts on a company they can see
    without switching to it first.

    Args:
        request: The current request (``request.tenant`` set by the middleware).
        company_id: The company to check.

    Returns:
        True for customer admins and for owners, members and accountants of
        that company; always False during a read-only "log in as" session or
        for a company the user cannot see.
    """
    from ledgerax.tenancy.models import Membership

    if getattr(request, "login_as", None):
        return False
    tenant = getattr(request, "tenant", None)
    if tenant is None or company_id not in {c.pk for c in tenant.companies}:
        return False
    if tenant.is_account_admin:
        return True
    role = (
        Membership.objects.filter(company_id=company_id, user=request.user.pk)
        .values_list("role", flat=True)
        .first()
    )
    return role in WRITE_ROLES


def _modules(request: HttpRequest) -> CompanyModules:
    """The active company's modules, or only the core when there is no tenant.

    Args:
        request: The current request.

    Returns:
        The modules.
    """
    tenant = getattr(request, "tenant", None)
    return tenant.modules if tenant is not None else modules_for(None)


def _process_nav(request: HttpRequest) -> dict[str, Any]:
    """Process counts per sidebar section, for the badges and ⓘ panels.

    Args:
        request: The current request.

    Returns:
        Section title -> :class:`~ledgerax.processes.services.SidebarSummary`;
        empty without an active company.
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None or tenant.company is None:
        return {}
    from django.utils import timezone

    from ledgerax.processes.services import sidebar_summary

    return sidebar_summary(
        tenant.company, tenant.modules, timezone.localdate(), sees_payroll=tenant.sees_payroll
    )


def shell(
    request: HttpRequest, template: str, context: dict[str, Any], active: str
) -> HttpResponse:
    """Render a page inside the app shell (sidebar, top bar).

    Args:
        request: The current request.
        template: Template name.
        context: Page-specific context.
        active: Slug of the sidebar item to highlight.

    Returns:
        The rendered response.
    """
    modules = _modules(request)
    if active == "vat" and not modules.has("vat"):
        active = "kor"  # the sidebar item that takes its place under the KOR
    return render(
        request,
        template,
        {
            "navigation": navigation_for(modules),
            "process_nav": _process_nav(request),
            "active_nav": active,
            "can_write": can_write(request),
            **context,
        },
    )


def company_view(
    active: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Decorate a module view: sign-in, active company, and write permission for POST.

    The wrapped view receives the active company as ``request.company``.

    Args:
        active: Sidebar slug to highlight, also used for the "no access" page.

    Returns:
        The decorator.
    """

    def decorator(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        """Wrap ``view`` with the checks."""

        @login_required
        @wraps(view)
        def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            """Run the checks, then the view.

            Raises:
                PermissionDenied: For a POST by a user who may only read.
            """
            tenant = request.tenant  # type: ignore[attr-defined]
            if tenant.company is None:
                return shell(request, "web/no_access.html", {}, active)
            if request.method == "POST" and not can_write(request):
                raise PermissionDenied("Your role in this company is read-only.")
            request.company = tenant.company  # type: ignore[attr-defined]
            return view(request, *args, **kwargs)

        return wrapped

    return decorator
