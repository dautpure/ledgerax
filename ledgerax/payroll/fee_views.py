"""Management fee screens: agreements, the fee calculation, monthly invoices and the yearly review.

The provider (usually the holding) sets up and changes the agreement; the
client (the operating BV) can open it read-only from its own books.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ledgerax.payroll import fees, services
from ledgerax.payroll.dga import group_companies
from ledgerax.payroll.forms import FeeReviewForm, ManagementAgreementForm
from ledgerax.payroll.models import Employee, ManagementAgreement, ManagementFeeCharge
from ledgerax.payroll.views import MONTHS, _year, payroll_view
from ledgerax.web.access import shell


def shell_page(request: HttpRequest, template: str, context: dict[str, Any]) -> HttpResponse:
    """Render a management fee page in the app shell.

    Args:
        request: The current request.
        template: Template name.
        context: Page context.

    Returns:
        The response.
    """
    return shell(request, template, context, "management-fee")


def _agreement(request: HttpRequest, pk: int, *, provider: bool = False) -> ManagementAgreement:
    """Load an agreement the active company is party to.

    Args:
        request: The current request.
        pk: Agreement id.
        provider: Require the active company to be the provider (for changes).

    Returns:
        The agreement.

    Raises:
        PermissionDenied: If ``provider`` and the active company is the client.
    """
    company = request.company  # type: ignore[attr-defined]
    agreement = get_object_or_404(
        ManagementAgreement.objects.select_related("company", "client", "director"),
        Q(company=company) | Q(client=company),
        pk=pk,
    )
    if provider and agreement.company_id != company.pk:
        raise PermissionDenied("Only the company that provides the director changes this.")
    return agreement


@payroll_view("management-fee")
def agreements(request: HttpRequest) -> HttpResponse:
    """Management agreements the active company provides or receives.

    Args:
        request: GET.

    Returns:
        The page.
    """
    company = request.company  # type: ignore[attr-defined]
    year = dt.date.today().year
    rows = []
    for a in ManagementAgreement.objects.filter(
        Q(company=company) | Q(client=company)
    ).select_related("company", "client", "director"):
        rows.append({"a": a, "calc": fees.calculation(a, year), "charged": fees.charged(a, year)})
    context = {
        "rows": rows,
        "year": year,
        "is_holding": any(c.parent_id == company.pk for c in group_companies(company)),
    }
    return shell_page(request, "payroll/agreements.html", context)


@payroll_view("management-fee")
def agreement_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Set up or change an agreement (provider side).

    Args:
        request: GET, or POST with the agreement.
        pk: Agreement id when editing.

    Returns:
        The form, or a redirect to the agreement.
    """
    company = request.company  # type: ignore[attr-defined]
    if pk:
        agreement = _agreement(request, pk, provider=True)
    else:
        agreement = ManagementAgreement(
            account_id=company.account_id,
            company=company,
            start_date=dt.date.today().replace(month=1, day=1),
            director=Employee.objects.filter(company=company, is_director=True).first(),
        )
    clients = [c for c in group_companies(company) if c.pk != company.pk]
    form = ManagementAgreementForm(
        request.POST or None,
        instance=agreement,
        clients=clients,
        directors=list(Employee.objects.filter(company=company)),
    )
    if request.method == "POST":
        if "delete" in request.POST and agreement.pk:
            if agreement.charges.exists():
                messages.error(request, "Fees were invoiced under it; set an end date instead.")
                return redirect("payroll:agreement", agreement.pk)
            agreement.delete()
            messages.success(request, "Agreement deleted.")
            return redirect("payroll:agreements")
        if form.is_valid():
            form.save()
            messages.success(request, "Agreement saved.")
            return redirect("payroll:agreement", agreement.pk)
    return shell_page(
        request,
        "payroll/agreement_form.html",
        {"form": form, "agreement": agreement, "clients": clients},
    )


@payroll_view("management-fee")
def agreement_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """An agreement: the fee calculation, the months invoiced and the yearly reviews.

    Args:
        request: GET with an optional ``?year=``.
        pk: Agreement id.

    Returns:
        The page.
    """
    agreement = _agreement(request, pk)
    year = _year(request)
    charges = {
        c.month: c
        for c in ManagementFeeCharge.objects.filter(agreement=agreement, year=year).select_related(
            "invoice", "bill"
        )
    }
    months = []
    for m in range(1, 13):
        first = dt.date(year, m, 1)
        months.append(
            {
                "month": m,
                "name": MONTHS[m - 1],
                "charge": charges.get(m),
                "active": agreement.active_on(services.month_end(year, m))
                or agreement.active_on(first),
            }
        )
    context = {
        "a": agreement,
        "year": year,
        "calc": fees.calculation(agreement, year),
        "months": months,
        "charged": fees.charged(agreement, year),
        "is_provider": agreement.company_id == request.company.pk,  # type: ignore[attr-defined]
        "reviews": agreement.reviews.all(),
    }
    return shell_page(request, "payroll/agreement.html", context)


@payroll_view("management-fee")
@require_POST
def agreement_use_suggested(request: HttpRequest, pk: int) -> HttpResponse:
    """Set the fixed monthly fee to the cost-plus amount of the year.

    Args:
        request: POST with ``year``.
        pk: Agreement id.

    Returns:
        A redirect to the agreement.
    """
    agreement = _agreement(request, pk, provider=True)
    year = int(request.POST.get("year") or dt.date.today().year)
    calc = fees.calculation(agreement, year)
    agreement.monthly_fee = calc.suggested_monthly
    agreement.fee_basis = ManagementAgreement.Basis.FIXED
    agreement.save(update_fields=["monthly_fee", "fee_basis"])
    messages.success(request, f"The monthly fee is now {calc.suggested_monthly}.")
    return redirect(f"{reverse('payroll:agreement', args=[pk])}?year={year}")


@payroll_view("management-fee")
@require_POST
def charge_create(request: HttpRequest, pk: int, year: int, month: int) -> HttpResponse:
    """Prepare a month's fee: draft invoice in the provider, draft bill in the client.

    Args:
        request: POST.
        pk: Agreement id.
        year: Year.
        month: Month.

    Returns:
        A redirect to the agreement.
    """
    agreement = _agreement(request, pk, provider=True)
    try:
        charge = fees.create_charge(agreement, year, month, request.user)  # type: ignore[arg-type]
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"Draft invoice and bill for {MONTHS[month - 1]} {year} ready ({charge.amount}).",
        )
    return redirect(f"{reverse('payroll:agreement', args=[pk])}?year={year}")


@payroll_view("management-fee")
@require_POST
def charge_remove(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove a prepared month while its invoice and bill are drafts.

    Args:
        request: POST.
        pk: Charge id.

    Returns:
        A redirect to the agreement.
    """
    charge = get_object_or_404(
        ManagementFeeCharge,
        pk=pk,
        agreement__company=request.company,  # type: ignore[attr-defined]
    )
    try:
        fees.remove_charge(charge)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Draft invoice and bill removed.")
    return redirect(
        f"{reverse('payroll:agreement', args=[charge.agreement_id])}?year={charge.year}"
    )


@payroll_view("management-fee")
def agreement_print(request: HttpRequest, pk: int) -> HttpResponse:
    """Printable management agreement.

    Args:
        request: GET.
        pk: Agreement id.

    Returns:
        The printable page.
    """
    agreement = _agreement(request, pk)
    calc = fees.calculation(agreement, agreement.start_date.year)
    return render(
        request,
        "payroll/agreement_print.html",
        {"a": agreement, "calc": calc, "unity": calc.vat_unity},
    )


@payroll_view("management-fee")
def calculation_print(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """Printable fee calculation of a year.

    Args:
        request: GET.
        pk: Agreement id.
        year: Calendar year.

    Returns:
        The printable page.
    """
    agreement = _agreement(request, pk)
    return render(
        request,
        "payroll/calculation_print.html",
        {"a": agreement, "calc": fees.calculation(agreement, year), "year": year},
    )


@payroll_view("management-fee")
def review(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """The yearly arm's-length review: inputs and outcome.

    Args:
        request: GET, or POST with the review.
        pk: Agreement id.
        year: Calendar year.

    Returns:
        The page, or a redirect after saving.
    """
    agreement = _agreement(request, pk)
    row = fees.review_for(agreement, year)
    form = FeeReviewForm(request.POST or None, instance=row)
    if request.method == "POST":
        if agreement.company_id != request.company.pk:  # type: ignore[attr-defined]
            raise PermissionDenied("The provider records the review.")
        if form.is_valid():
            saved = form.save(commit=False)
            saved.reviewed_by = request.user  # type: ignore[assignment]
            saved.save()
            messages.success(request, "Review saved.")
            return redirect("payroll:review", pk=pk, year=year)
    context = {"a": agreement, "year": year, "form": form, "o": fees.evaluate_review(row)}
    return shell_page(request, "payroll/review.html", context)


@payroll_view("management-fee")
def review_print(request: HttpRequest, pk: int, year: int) -> HttpResponse:
    """Printable arm's-length review memo.

    Args:
        request: GET.
        pk: Agreement id.
        year: Calendar year.

    Returns:
        The printable page.
    """
    agreement = _agreement(request, pk)
    o = fees.evaluate_review(fees.review_for(agreement, year))
    return render(
        request,
        "payroll/review_print.html",
        {"a": agreement, "year": year, "o": o, "calc": fees.calculation(agreement, year)},
    )
