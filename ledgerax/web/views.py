"""Views for the tenant-facing app shell."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ledgerax.books.models import VatPeriod
from ledgerax.books.reports import balance, vat_summary
from ledgerax.core.models import AuditEvent
from ledgerax.core.money import ZERO
from ledgerax.purchases.services import payables_summary
from ledgerax.sales.models import Invoice
from ledgerax.sales.services import receivables_summary
from ledgerax.tenancy.context import SESSION_KEY, resolve
from ledgerax.tenancy.models import Company, Membership
from ledgerax.web.access import company_view, shell
from ledgerax.web.company_forms import CompanyDetailsForm
from ledgerax.web.navigation import find_item
from ledgerax.web.onboarding import greeting, setup_steps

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


def key_figures(company: Company, today: dt.date) -> dict[str, object]:
    """The dashboard's four headline figures, all read from the books.

    Args:
        company: The active company.
        today: Local date, which picks the current VAT quarter.

    Returns:
        Bank balance, receivables, payables, and the VAT payable for the
        current quarter with its period.
    """
    quarter = (today.month - 1) // 3 + 1
    period = VatPeriod.objects.filter(company=company, year=today.year, quarter=quarter).first()
    vat_payable = vat_summary(period)[1] if period else ZERO
    return {
        "bank": balance(company, "bank"),
        "receivable": receivables_summary(company),
        "payable": payables_summary(company),
        "vat_period": period or VatPeriod(company=company, year=today.year, quarter=quarter),
        "vat_payable": vat_payable,
    }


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
        return _shell(request, "web/no_access.html", {}, "dashboard")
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
    if tenant.company:
        invoices = Invoice.objects.filter(company=tenant.company).exclude(status="draft").count()
        steps = setup_steps(tenant.company, len(members), invoices)
        figures = key_figures(tenant.company, today)
    context = {
        "recent_activity": recent,
        "members": members,
        "greeting": greeting(now.hour),
        "setup_steps": steps,
        "setup_done": sum(1 for s in steps if s.done),
        "quarter": f"Q{(today.month - 1) // 3 + 1} {today.year}",
        "today": today,
        "figures": figures,
    }
    return _shell(request, "web/dashboard.html", context, "dashboard")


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
    ctx = resolve(request.user, company_id)  # type: ignore[arg-type]
    if ctx.company is None or ctx.company.pk != company_id:
        messages.error(request, "You don't have access to that company.")
    else:
        request.session[SESSION_KEY] = company_id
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
    may_edit = tenant.role in {"owner", "admin"}
    form = CompanyDetailsForm(request.POST or None, instance=company)
    if not may_edit:
        for field in form.fields.values():
            field.disabled = True
    if request.method == "POST" and may_edit and form.is_valid():
        form.save()
        messages.success(request, "Company details saved.")
        return redirect("web:company")
    return _shell(request, "web/company.html", {"form": form, "may_edit": may_edit}, "company")
