"""Views for read-only "log in as" sessions and choosing customer admins.

The platform admin drills down from a customer account to its companies and
their users (with roles), and starts a session from there; a customer admin
starts a session from the Users & access screen
(:func:`ledgerax.web.team_views.user_login_as`). Both end with
:func:`login_as_stop`.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, IntegerField, OuterRef, Q, QuerySet, Subquery
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ledgerax.core.console import CONTEXT_ACCOUNT_KEY
from ledgerax.tenancy import impersonation
from ledgerax.tenancy.admins import LastAdminError, admin_candidate, set_customer_admin
from ledgerax.tenancy.models import Account, AccountUser, Company, Membership
from ledgerax.users.models import User


def _count(qs: QuerySet) -> Subquery:
    """Count the rows of a correlated queryset, for use in ``annotate``.

    Args:
        qs: A queryset filtered on ``OuterRef("pk")``.

    Returns:
        A subquery giving the count (0 when there are none).
    """
    counted = qs.order_by().values("account_id").annotate(n=Count("pk")).values("n")
    return Subquery(counted, output_field=IntegerField())


def _require_platform_login_as() -> None:
    """Hide platform "log in as" where it is switched off.

    Raises:
        Http404: If ``LEDGERAX_PLATFORM_LOGIN_AS`` is false.
    """
    if not impersonation.platform_login_as_enabled():
        raise Http404("Log in as is switched off")


@staff_member_required
def platform_login_as(request: HttpRequest) -> HttpResponse:
    """Step 1 of platform "log in as": pick a customer account.

    Args:
        request: GET with optional ``q`` (customer name or a user's e-mail) and ``page``.

    Returns:
        The account list inside the platform area.
    """
    q = (request.GET.get("q") or "").strip()
    accounts = Account.objects.select_related("plan").annotate(
        company_count=_count(Company.objects.filter(account=OuterRef("pk"))),
        user_count=_count(AccountUser.objects.filter(account=OuterRef("pk"))),
    )
    if q:
        by_user = AccountUser.objects.filter(user__email__icontains=q).values("account_id")
        accounts = accounts.filter(Q(name__icontains=q) | Q(pk__in=by_user))
    page = Paginator(accounts.order_by("name"), 50).get_page(request.GET.get("page"))
    admins: dict[int, list[User]] = {}
    for link in AccountUser.objects.filter(
        account__in=list(page.object_list), is_admin=True
    ).select_related("user"):
        admins.setdefault(link.account_id, []).append(link.user)
    rows = [(a, admins.get(a.pk, [])) for a in page.object_list]
    context = {
        **admin.site.each_context(request),
        "title": "Customers and users",
        "rows": rows,
        "page": page,
        "q": q,
    }
    return render(request, "platform/login_as.html", context)


@staff_member_required
def platform_account(request: HttpRequest, pk: int) -> HttpResponse:
    """Step 2: one customer's companies, with each company's users and roles.

    The customer admins are listed first (they see every company). Each user
    has a "Log in as" button that opens that company; the platform admin can
    also make a user customer admin or take the role away here.

    Args:
        request: GET from a platform admin.
        pk: The customer account.

    Returns:
        The account page inside the platform area.
    """
    account = get_object_or_404(Account, pk=pk)
    links = list(
        AccountUser.objects.filter(account=account).select_related("user").order_by("user__email")
    )
    companies = list(Company.objects.filter(account=account).select_related("parent"))
    members: dict[int, list[Membership]] = {}
    with_role: set[int] = set()
    for m in Membership.objects.filter(account=account).select_related("user"):
        members.setdefault(m.company_id, []).append(m)
        with_role.add(m.user_id)
    admin_ids = {lk.user_id for lk in links if lk.is_admin}
    context = {
        **admin.site.each_context(request),
        "title": account.name,
        "account": account,
        "admins": [link for link in links if link.is_admin],
        "links": links,
        "companies": [
            (
                c,
                [
                    (m, m.user_id in admin_ids)
                    for m in sorted(members.get(c.pk, []), key=lambda m: m.user.email)
                ],
            )
            for c in group_order(companies)
        ],
        "unassigned": [lk for lk in links if lk.user_id not in with_role and not lk.is_admin],
        "suggested": None if any(lk.is_admin for lk in links) else admin_candidate(account),
    }
    return render(request, "platform/account.html", context)


@staff_member_required
@require_POST
def platform_set_admin(request: HttpRequest, pk: int, user_pk: int) -> HttpResponse:
    """Make a user customer admin of an account, or take the role away.

    Args:
        request: POST with ``is_admin`` = "1" or "0".
        pk: The customer account.
        user_pk: The user.

    Returns:
        A redirect back to the account page.
    """
    account = get_object_or_404(Account, pk=pk)
    link = get_object_or_404(
        AccountUser.objects.select_related("user"), account=account, user=user_pk
    )
    try:
        set_customer_admin(account, link, request.POST.get("is_admin") == "1")
    except LastAdminError as exc:
        messages.error(request, str(exc))
    else:
        verb = "is now" if link.is_admin else "is no longer"
        messages.success(request, f"{link.user.email} {verb} customer admin of {account.name}.")
    return redirect("platform_account", pk=account.pk)


@staff_member_required
@require_POST
def platform_login_as_start(request: HttpRequest, pk: int) -> HttpResponse:
    """Step 3: start a read-only session as a customer user.

    Args:
        request: POST from a platform admin, optionally with ``company`` to open.
        pk: The customer user to view as.

    Returns:
        A redirect to the customer app's dashboard.
    """
    _require_platform_login_as()
    target = get_object_or_404(User, pk=pk)
    impersonation.start(request, target, None)
    try:
        company_id = int(request.POST.get("company", ""))
    except ValueError:
        company_id = 0
    if company_id:
        request.session[impersonation.COMPANY_KEY] = company_id
    return redirect("web:dashboard")


def _back(request: HttpRequest) -> str:
    """Return the safe ``next`` address of a console form, or the platform home.

    Args:
        request: The request carrying ``next`` in GET or POST.

    Returns:
        A local URL.
    """
    target = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return target
    return "/" + settings.PLATFORM_URL


@staff_member_required
def platform_context(request: HttpRequest) -> HttpResponse:
    """Choose the customer shown in the console's "Log in as customer" bar.

    The choice is kept in the session, so it stays while the platform admin
    moves between sections. An empty ``account`` clears it.

    Args:
        request: GET with ``account`` (an account id) and ``next``.

    Returns:
        A redirect back to the page the bar was on.
    """
    try:
        pk = int(request.GET.get("account", ""))
    except ValueError:
        request.session.pop(CONTEXT_ACCOUNT_KEY, None)
    else:
        request.session[CONTEXT_ACCOUNT_KEY] = get_object_or_404(Account, pk=pk).pk
    return redirect(_back(request))


@staff_member_required
@require_POST
def platform_view_as(request: HttpRequest) -> HttpResponse:
    """Start a read-only session as the user picked in the console bar.

    The user must belong to the customer chosen in the bar, so the bar can
    never open someone outside that customer.

    Args:
        request: POST with ``user`` (a user id).

    Returns:
        A redirect into the customer app, or back with a message when no
        user was picked.
    """
    _require_platform_login_as()
    account_id = request.session.get(CONTEXT_ACCOUNT_KEY)
    try:
        user_id = int(request.POST.get("user", ""))
    except ValueError:
        messages.error(request, "Pick a customer and one of its users first.")
        return redirect(_back(request))
    get_object_or_404(AccountUser, account_id=account_id, user_id=user_id)
    return platform_login_as_start(request, user_id)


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


def group_order(companies: list[Company]) -> list[Company]:
    """Order companies top-down through the group: each parent before its subsidiaries.

    Args:
        companies: Companies of one account.

    Returns:
        The same companies, holdings first, siblings by name.
    """
    ids = {c.pk for c in companies}
    children: dict[int | None, list[Company]] = {}
    for c in companies:
        parent = c.parent_id if c.parent_id in ids else None
        children.setdefault(parent, []).append(c)
    ordered: list[Company] = []

    def walk(parent: int | None) -> None:
        """Append the children of ``parent`` and their own subsidiaries."""
        for c in sorted(children.get(parent, []), key=lambda c: c.name):
            ordered.append(c)
            walk(c.pk)

    walk(None)
    return ordered
