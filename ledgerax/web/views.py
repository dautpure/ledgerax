"""Views for the tenant-facing app shell."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ledgerax.compliance.calendar import sync_calendar
from ledgerax.compliance.models import ComplianceTask
from ledgerax.compliance.timeline import build_timeline, clamp_range
from ledgerax.core.models import AuditEvent
from ledgerax.outbox.services import problems
from ledgerax.reserves.services import reserve_for
from ledgerax.sales.models import Invoice
from ledgerax.signup.models import JoinRequest
from ledgerax.tenancy.context import company_session_key, resolve
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company, Membership
from ledgerax.web.access import can_write, company_view, may_write_in, shell
from ledgerax.web.company_forms import CompanyDetailsForm, CompanyLinkForm
from ledgerax.web.figures import actions_needed, free_cash, key_figures
from ledgerax.web.group import build_tree, find, totals
from ledgerax.web.navigation import find_item
from ledgerax.web.onboarding import greeting, setup_steps

#: How many open deadlines the dashboard lists under the timeline.
UPCOMING_LIMIT = 5

PHASE_NAMES = {
    2: "Core books + invoicing",
    3: "Bank + VAT",
    4: "Compliance + year-end",
    5: "Salary + DGA",
}


def _shell(request: HttpRequest, template: str, context: dict, active: str) -> HttpResponse:
    """Render a page inside the app shell (see :func:`ledgerax.web.access.shell`).

    Args:
        request: The current request.
        template: Template name.
        context: Page-specific context.
        active: Slug of the sidebar item to highlight.

    Returns:
        The rendered response.
    """
    return shell(request, template, context, active)


def upcoming_obligations(company: Company, today: dt.date) -> list[ComplianceTask]:
    """The next open deadlines of a company, overdue ones first.

    Brings the compliance calendar up to date first, the same way the
    calendar screen does, so a company whose calendar was never opened still
    shows its deadlines. Call it before :func:`build_timeline`.

    Args:
        company: The company.
        today: Local date.

    Returns:
        Up to :data:`UPCOMING_LIMIT` open tasks, ordered by due date.
    """
    with system_setup():
        sync_calendar(company, today)
    return list(
        ComplianceTask.objects.filter(company=company, status=ComplianceTask.Status.OPEN).order_by(
            "due_date", "title"
        )[:UPCOMING_LIMIT]
    )


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    """Show the overview for the active company.

    The key figures come from the ledger, so they always agree with the books.

    Args:
        request: The current request.

    Returns:
        The dashboard, or a "no access yet" page for users without an account.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if tenant.account is None:
        join_request = (
            JoinRequest.objects.filter(user=request.user.pk).order_by("-created_at").first()
        )
        return _shell(request, "web/no_access.html", {"join_request": join_request}, "dashboard")
    recent = AuditEvent.objects.filter(account=tenant.account).select_related("actor")[:6]
    members = (
        Membership.objects.filter(company=tenant.company).select_related("user").order_by("role")
        if tenant.company
        else Membership.objects.none()
    )
    now = timezone.localtime()
    today = now.date()
    steps = []
    figures: dict[str, object] = {}
    upcoming: list[ComplianceTask] = []
    context_timeline = None
    actions: list = []
    cash = reserve = None
    if tenant.company:
        invoices = Invoice.objects.filter(company=tenant.company).exclude(status="draft").count()
        steps = setup_steps(tenant.company, len(members), invoices)
        figures = key_figures(tenant.company, today)
        upcoming = upcoming_obligations(tenant.company, today)
        back, ahead = clamp_range(request.GET.get("back"), request.GET.get("ahead"))
        context_timeline = build_timeline(tenant.company, today, back, ahead)
        overdue = ComplianceTask.objects.filter(
            company=tenant.company, status=ComplianceTask.Status.OPEN, due_date__lt=today
        ).count()
        actions = actions_needed(figures, overdue, len(problems(tenant.company)))
        reserve = reserve_for(tenant.company, today)
        cash = free_cash(figures, reserve)
    context = {
        "recent_activity": recent,
        "members": members,
        "greeting": greeting(now.hour),
        "setup_steps": steps,
        "setup_done": sum(1 for s in steps if s.done),
        "next_step": next((s for s in steps if not s.done), None),
        "quarter": f"Q{(today.month - 1) // 3 + 1} {today.year}",
        "today": today,
        "figures": figures,
        "upcoming": upcoming,
        "timeline": context_timeline,
        "actions": actions,
        "cash": cash,
        "reserve": reserve,
    }
    return _shell(request, "web/dashboard.html", context, "dashboard")


@company_view("dashboard")
def obligations_timeline(request: HttpRequest) -> HttpResponse:
    """The dashboard's obligations card on its own, for the Earlier / Later buttons (HTMX).

    Query parameters ``back`` and ``ahead`` set the years shown around the
    current one (up to 10 back and 3 ahead).

    Args:
        request: GET.

    Returns:
        The card, or a redirect to the dashboard for a normal page load.
    """
    company = request.company  # type: ignore[attr-defined]
    if not request.headers.get("HX-Request"):
        return redirect(f"{reverse('web:dashboard')}?{request.GET.urlencode()}#obligations")
    today = timezone.localdate()
    back, ahead = clamp_range(request.GET.get("back"), request.GET.get("ahead"))
    context = {
        "upcoming": upcoming_obligations(company, today),
        "timeline": build_timeline(company, today, back, ahead),
        "today": today,
    }
    return _shell(request, "web/_obligations.html", context, "dashboard")


@login_required
@require_POST
def switch_company(request: HttpRequest) -> HttpResponse:
    """Make another company the active one for this session.

    Args:
        request: POST with ``company_id`` and optional ``next``.

    Returns:
        A redirect to ``next`` (same host only) or the dashboard.
    """
    try:
        company_id = int(request.POST.get("company_id", ""))
    except ValueError:
        company_id = 0
    login_as = getattr(request, "login_as", None)
    ctx = resolve(
        request.user,  # type: ignore[arg-type]
        company_id,
        account_id=login_as.account_id if login_as else None,
    )
    if ctx.company is None or ctx.company.pk != company_id:
        messages.error(request, "You don't have access to that company.")
    else:
        request.session[company_session_key(request)] = company_id
        messages.success(request, f"Switched to {ctx.company.name}.")
    nxt = request.POST.get("next") or ""
    if url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("web:dashboard")


@login_required
def activity(request: HttpRequest) -> HttpResponse:
    """List the audit log of the active account, newest first.

    Args:
        request: The current request; ``page`` selects the page.

    Returns:
        The activity log page.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if tenant.account is None:
        return _shell(request, "web/no_access.html", {}, "activity")
    events = AuditEvent.objects.filter(account=tenant.account).select_related("actor")
    page = Paginator(events, 50).get_page(request.GET.get("page"))
    return _shell(request, "web/activity.html", {"page": page}, "activity")


@login_required
def coming_soon(request: HttpRequest, module: str) -> HttpResponse:
    """Placeholder for a module that a later roadmap phase delivers.

    Args:
        request: The current request.
        module: Navigation slug of the module.

    Returns:
        The placeholder page.

    Raises:
        Http404: If the module is unknown.
    """
    item = find_item(module)
    if item is None:
        raise Http404("Unknown module")
    if item.url_name:
        return redirect(item.url_name)
    return _shell(
        request,
        "web/coming_soon.html",
        {"item": item, "phase_name": PHASE_NAMES.get(item.phase, "")},
        item.slug,
    )


@company_view("company")
def company_details(request: HttpRequest) -> HttpResponse:
    """Show and edit the active company's details printed on invoices.

    Owners and account admins may edit; other roles see the details read-only.

    Args:
        request: GET to show the form, POST to save it.

    Returns:
        The form page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    tenant = request.tenant  # type: ignore[attr-defined]
    may_edit = tenant.role in {"owner", "admin"} and can_write(request)
    form = CompanyDetailsForm(request.POST or None, instance=company)
    if not may_edit:
        for field in form.fields.values():
            field.disabled = True
    if request.method == "POST" and may_edit and form.is_valid():
        form.save()
        messages.success(request, "Company details saved.")
        return redirect("web:company")
    context = {
        "form": form,
        "may_edit": may_edit,
        "may_link": tenant.is_account_admin and can_write(request),
        "subsidiaries": company.subsidiaries.filter(
            pk__in=[c.pk for c in tenant.companies]
        ).order_by("name"),
    }
    return _shell(request, "web/company.html", context, "company")


@company_view("group")
def group_structure(request: HttpRequest) -> HttpResponse:
    """The group overview: every company the user can open, its figures and documents, and the tree.

    The top panel lists the companies as tiles. Picking one (``?company=<id>``)
    shows that company's receivable, payable and VAT to pay, its open items,
    an Edit button for owners and customer admins, and its documents; without
    a pick the panel shows the whole group's totals. HTMX swaps only the panel
    (``HX-Target: group-overview``), so the tree below stays put. Each tree
    node keeps its popup with key figures.

    Args:
        request: The current request; ``company`` picks a company.

    Returns:
        The group page, or just the panel for an HTMX request.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    today = timezone.localdate()
    roots = build_tree(tenant.companies, today)
    nodes = [n for root in roots for n in root.walk()]
    raw = request.GET.get("company", "")
    selected = find(roots, int(raw)) if raw.isdigit() else None
    if tenant.is_account_admin:
        roles = {n.company.pk: "admin" for n in nodes}
    else:
        roles = dict(
            Membership.objects.filter(
                user=request.user.pk, company__in=[n.company for n in nodes]
            ).values_list("company_id", "role")
        )
    tiles = [(n, roles.get(n.company.pk)) for n in nodes]
    may_link = tenant.is_account_admin and can_write(request)
    context = {
        "roots": roots,
        "nodes": nodes,
        "tiles": tiles,
        "totals": totals(roots),
        "selected": selected,
        "selected_role": roles.get(selected.company.pk) if selected else None,
        "may_edit": bool(
            selected
            and may_write_in(request, selected.company.pk)
            and roles.get(selected.company.pk) in {"admin", "owner"}
        ),
        "today": today,
        "quarter": f"Q{(today.month - 1) // 3 + 1} {today.year}",
        "may_link": may_link,
    }
    partial = request.headers.get("HX-Target") == "group-overview"
    template = "web/_group_overview.html" if partial else "web/group.html"
    response = _shell(request, template, context, "group")
    patch_vary_headers(response, ["HX-Target"])
    return response


@company_view("group")
def company_link(request: HttpRequest, pk: int) -> HttpResponse:
    """Set or change the parent company and ownership share of a company.

    Only account admins may change links, because they see every company in
    the account; anyone else gets 403.

    Args:
        request: GET to show the form, POST to save it; ``next`` may name
            ``company`` to return to the company details page.
        pk: The company to link.

    Returns:
        The form page, or a redirect after saving.

    Raises:
        PermissionDenied: If the user is not an account admin.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if not tenant.is_account_admin:
        raise PermissionDenied("Only account admins can change the group structure.")
    company = get_object_or_404(Company, pk=pk, account=tenant.account)
    form = CompanyLinkForm(request.POST or None, instance=company)
    back = "web:company" if request.GET.get("next") == "company" else "web:group"
    if request.method == "POST" and form.is_valid():
        form.save()
        parent = company.parent.name if company.parent else "no parent (top of the group)"
        messages.success(request, f"{company.name} is now linked to {parent}.")
        return redirect(back)
    return _shell(
        request,
        "web/company_link.html",
        {"form": form, "company": company, "back": back},
        "group",
    )
