"""Companies screen: list, view, edit and (customer admins) add companies.

Everyone sees the companies they can open (customer admins: all companies in
the account; other users: the ones they have a role in). Owners and customer
admins may edit a company; only customer admins may add one.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from ledgerax.books.chart import ensure_chart
from ledgerax.books.tax import ensure_tax_rates
from ledgerax.modules.rules import MODULES, is_switchable, modules_for
from ledgerax.modules.services import sync_compliance
from ledgerax.plans.usage import check_plan_alert
from ledgerax.tenancy.models import AccountUser, Company, Membership
from ledgerax.web.access import can_write, shell
from ledgerax.web.company_forms import CompanyForm, NewCompanyForm


def _visible_company(request: HttpRequest, pk: int) -> Company:
    """Return a company the user may open, or 404.

    Args:
        request: The current request.
        pk: The company id.

    Returns:
        The company.

    Raises:
        Http404: If the user can't see it.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    for company in tenant.companies:
        if company.pk == pk:
            return company
    raise Http404("No such company")


def _role_in(request: HttpRequest, company: Company) -> str | None:
    """The user's role in a company: ``admin`` for a customer admin, else the membership role.

    Args:
        request: The current request.
        company: A company the user can see.

    Returns:
        The role, or None.
    """
    if request.tenant.is_account_admin:  # type: ignore[attr-defined]
        return "admin"
    membership = Membership.objects.filter(company=company, user=request.user.pk).first()
    return membership.role if membership else None


def _may_edit(request: HttpRequest, company: Company) -> bool:
    """Whether the user may edit a company: customer admins and owners, never read-only sessions.

    Args:
        request: The current request.
        company: The company.

    Returns:
        True when allowed.
    """
    return can_write(request) and _role_in(request, company) in {"admin", "owner"}


@login_required
def companies(request: HttpRequest) -> HttpResponse:
    """List the companies the user can open.

    Args:
        request: The current request.

    Returns:
        The Companies page.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if tenant.account is None:
        return shell(request, "web/no_access.html", {}, "companies")
    roles = dict(
        Membership.objects.filter(user=request.user.pk, company__in=tenant.companies).values_list(
            "company_id", "role"
        )
    )
    rows = [(c, "admin" if tenant.is_account_admin else roles.get(c.pk)) for c in tenant.companies]
    context = {"rows": rows, "may_add": tenant.is_account_admin and can_write(request)}
    return shell(request, "web/companies.html", context, "companies")


@login_required
def company_view(request: HttpRequest, pk: int) -> HttpResponse:
    """Show one company: details, group position and who has access.

    Args:
        request: The current request.
        pk: The company id.

    Returns:
        The company page.
    """
    company = _visible_company(request, pk)
    tenant = request.tenant  # type: ignore[attr-defined]
    people = list(
        Membership.objects.filter(company=company).select_related("user").order_by("user__email")
    )
    admins = list(
        AccountUser.objects.filter(account=company.account_id, is_admin=True)
        .select_related("user")
        .order_by("user__email")
    )
    visible = {c.pk for c in tenant.companies}
    mods = modules_for(company)
    in_group = company.in_group
    hidden = [(m, is_switchable(m, company, in_group=in_group)) for m in mods.hidden]
    context = {
        "modules": mods,
        "module_labels": [(m.code, m.label) for m in MODULES if m.code in mods.enabled],
        "hidden_modules": hidden,
        "company": company,
        "people": people,
        "admins": admins,
        "subsidiaries": [s for s in company.subsidiaries.order_by("name") if s.pk in visible],
        "role": _role_in(request, company),
        "may_edit": _may_edit(request, company),
        "may_link": tenant.is_account_admin and can_write(request),
        "is_active": tenant.company is not None and tenant.company.pk == company.pk,
    }
    return shell(request, "web/company_view.html", context, "companies")


@login_required
def company_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a company's details.

    Args:
        request: GET for the form, POST to save; ``?next=group`` returns to
            the group overview with this company selected.
        pk: The company id.

    Returns:
        The form, or a redirect to the company page (or the group overview)
        after saving.

    Raises:
        PermissionDenied: If the user is not an owner of the company or a
            customer admin.
    """
    company = _visible_company(request, pk)
    if not _may_edit(request, company):
        raise PermissionDenied("Only owners and customer admins can edit a company.")
    form = CompanyForm(request.POST or None, instance=company)
    back = (
        f"{reverse('web:group')}?company={company.pk}"
        if request.GET.get("next") == "group"
        else reverse("web:company_view", args=[company.pk])
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        sync_compliance(company)
        messages.success(request, f"{company.name} saved.")
        return redirect(back)
    return shell(
        request,
        "web/company_form.html",
        {
            "form": form,
            "company": company,
            "back": back,
            "switch_fields": _switch_fields(form),
            **_preview_context(company),
        },
        "companies",
    )


@login_required
def company_new(request: HttpRequest) -> HttpResponse:
    """Add a company to the account (customer admins only).

    The new company gets the standard chart of accounts and tax rates
    straight away.

    Args:
        request: GET for the form, POST to save.

    Returns:
        The form, or a redirect to the new company's page.

    Raises:
        PermissionDenied: If the user is not a customer admin.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    if tenant.account is None or not tenant.is_account_admin or not can_write(request):
        raise PermissionDenied("Only customer admins can add companies.")
    form = NewCompanyForm(request.POST or None, instance=Company(account=tenant.account))
    if request.method == "POST" and form.is_valid():
        company = form.save()
        sync_compliance(company)
        ensure_chart(company)
        ensure_tax_rates(company)
        messages.success(request, f"{company.name} added.")
        check_plan_alert(request.tenant.account)  # type: ignore[attr-defined]
        return redirect("web:company_view", pk=company.pk)
    return shell(
        request,
        "web/company_form.html",
        {
            "form": form,
            "company": None,
            "switch_fields": _switch_fields(form),
            **_preview_context(None),
        },
        "companies",
    )


def _switch_fields(form: CompanyForm) -> list[object]:
    """The yes/no switches shown as toggles, in order.

    Args:
        form: The company form.

    Returns:
        Bound fields for sells to customers, timesheets and property & vehicles.
    """
    return [form[f] for f in ("sells_to_customers", "uses_timesheets", "has_property_vehicles")]


def _preview_context(company: Company | None) -> dict[str, object]:
    """Data for the live "what this company will see" preview on the company form.

    Args:
        company: The company being edited, or None for a new one.

    Returns:
        ``module_rules`` (the rules as data), ``form_defaults`` (starting
        switches per legal form) and ``in_group``.
    """
    from ledgerax.modules.rules import defaults_for, rules_as_data

    return {
        "module_rules": rules_as_data(),
        "form_defaults": {
            form: {
                k: str(v) if not isinstance(v, bool) else v for k, v in defaults_for(form).items()
            }
            for form in Company.LegalForm.values
        },
        "in_group": bool(company and company.in_group),
        "granted": sorted(modules_for(company).granted) if company else [],
    }
