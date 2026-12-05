"""Views for read-only "log in as" sessions.

The platform admin picks a customer user on a platform page; a customer admin
starts a session from the Users & access screen
(:func:`ledgerax.web.team_views.user_login_as`). Both end with
:func:`login_as_stop`.
"""

from __future__ import annotations

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ledgerax.tenancy import impersonation
from ledgerax.tenancy.models import AccountUser
from ledgerax.users.models import User


def _require_platform_login_as() -> None:
    """Hide platform "log in as" where it is switched off.

    Raises:
        Http404: If ``LEDGERAX_PLATFORM_LOGIN_AS`` is false.
    """
    if not impersonation.platform_login_as_enabled():
        raise Http404("Log in as is switched off")


@staff_member_required
def platform_login_as(request: HttpRequest) -> HttpResponse:
    """List customer users the platform admin can view as, read-only.

    Args:
        request: GET with optional ``q`` (search) and ``page``.

    Returns:
        The page inside the platform area.
    """
    _require_platform_login_as()
    q = (request.GET.get("q") or "").strip()
    users = User.objects.filter(is_active=True, is_staff=False, is_superuser=False)
    if q:
        users = users.filter(
            Q(email__icontains=q)
            | Q(first_name__icontains=q)
            | Q(last_name__icontains=q)
            | Q(account_links__account__name__icontains=q)
        ).distinct()
    page = Paginator(users.order_by("email"), 50).get_page(request.GET.get("page"))
    links: dict[int, list[AccountUser]] = {}
    for link in AccountUser.objects.filter(user__in=list(page.object_list)).select_related(
        "account"
    ):
        links.setdefault(link.user_id, []).append(link)
    rows = [(u, links.get(u.pk, [])) for u in page.object_list]
    context = {
        **admin.site.each_context(request),
        "title": "Log in as a customer user",
        "rows": rows,
        "page": page,
        "q": q,
    }
    return render(request, "platform/login_as.html", context)


@staff_member_required
@require_POST
def platform_login_as_start(request: HttpRequest, pk: int) -> HttpResponse:
    """Start a read-only session as a customer user.

    Args:
        request: POST from a platform admin.
        pk: The customer user to view as.

    Returns:
        A redirect to the customer app's dashboard.
    """
    _require_platform_login_as()
    target = get_object_or_404(User, pk=pk)
    impersonation.start(request, target, None)
    return redirect("web:dashboard")


@login_required
@require_POST
def login_as_stop(request: HttpRequest) -> HttpResponse:
    """End the read-only session and go back to where it was started.

    Args:
        request: POST from the person in the session.

    Returns:
        A redirect to the platform page (platform admin) or the Users &
        access screen (customer admin).
    """
    session = impersonation.stop(request)
    if session is None:
        return redirect("web:dashboard")
    messages.success(request, f"Read-only session as {session.target.email} ended.")
    if session.kind == impersonation.PLATFORM:
        return redirect("platform_login_as")
    return redirect("web:users")
