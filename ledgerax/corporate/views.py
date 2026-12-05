"""Screens for the Vpb estimate, the fiscal unity, shareholders and dividends."""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import RestrictedError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ledgerax.books.posting import PostingError
from ledgerax.books.year_end import fiscal_year, year_of
from ledgerax.books.year_views import _require_close, can_close
from ledgerax.corporate import dividends as divs
from ledgerax.corporate import vpb
from ledgerax.corporate.forms import (
    DividendForm,
    FiscalUnityForm,
    ShareholderForm,
    VpbEstimateForm,
)
from ledgerax.corporate.models import (
    Dividend,
    FiscalUnity,
    FiscalUnityMember,
    Shareholder,
)
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company
from ledgerax.web.access import company_view, shell

# --- Vpb ----------------------------------------------------------------------


@company_view("vpb")
def vpb_index(request: HttpRequest) -> HttpResponse:
    """Show the Vpb estimate of the most recent financial year that has ended.

    Args:
        request: GET.

    Returns:
        The estimate page of that year.
    """
    company = request.company  # type: ignore[attr-defined]
    return _vpb_page(request, year_of(company, dt.date.today()) - 1)


@company_view("vpb")
def vpb_year(request: HttpRequest, year: int) -> HttpResponse:
    """The Vpb estimate of one year: figures, corrections, booking.

    Args:
        request: GET, or POST with the corrections.
        year: Financial year.

    Returns:
        The page, or a redirect after saving.
    """
    return _vpb_page(request, year)


def _vpb_page(request: HttpRequest, year: int) -> HttpResponse:
    """Render or save the Vpb estimate of a year (shared by the two views above).

    Args:
        request: GET, or POST with the corrections.
        year: Financial year.

    Returns:
        The page, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        est = vpb.estimate_for(company, year)
        fy = fiscal_year(company, year)
    form = VpbEstimateForm(request.POST or None, instance=est)
    if request.method == "POST":
        if est.provision_entry_id:
            messages.error(request, "Undo the booking before changing the estimate.")
            return redirect("corporate:vpb_year", year)
        if form.is_valid():
            form.save()
            messages.success(request, f"{est} saved.")
            return redirect("corporate:vpb_year", year)
    context = {
        "est": est,
        "fy": fy,
        "calc": vpb.calculate(est),
        "form": form,
        "year": year,
        "years": range(year_of(company, dt.date.today()), year - 3, -1),
        "is_holding": company.subsidiaries.exists(),
    }
    return shell(request, "corporate/vpb.html", context, "vpb")


@company_view("vpb")
@require_POST
def vpb_book(request: HttpRequest, year: int) -> HttpResponse:
    """Book the estimated Vpb as a cost of the year.

    Args:
        request: POST.
        year: Financial year.

    Returns:
        A redirect to the estimate.
    """
    _require_close(request)
    est = vpb.estimate_for(request.company, year)  # type: ignore[attr-defined]
    try:
        entry = vpb.book_provision(est, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Vpb {year} booked in {entry.number}.")
    return redirect("corporate:vpb_year", year)


@company_view("vpb")
@require_POST
def vpb_undo(request: HttpRequest, year: int) -> HttpResponse:
    """Reverse the booked Vpb.

    Args:
        request: POST.
        year: Financial year.

    Returns:
        A redirect to the estimate.
    """
    _require_close(request)
    est = vpb.estimate_for(request.company, year)  # type: ignore[attr-defined]
    try:
        vpb.undo_provision(est, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"The Vpb booking for {year} was reversed.")
    return redirect("corporate:vpb_year", year)


@company_view("vpb")
def vpb_unity(request: HttpRequest) -> HttpResponse:
    """Set up or change the Vpb fiscal unity headed by the active company.

    Only customer admins can change it; members must be subsidiaries the
    user can open and not already in another unity.

    Args:
        request: GET, or POST with the form (``delete`` to end the unity).

    Returns:
        The form, or a redirect after saving.

    Raises:
        PermissionDenied: For a POST by someone who isn't a customer admin.
    """
    company = request.company  # type: ignore[attr-defined]
    visible = {c.pk for c in request.tenant.companies}  # type: ignore[attr-defined]
    taken = set(
        FiscalUnityMember.objects.exclude(unity__parent=company).values_list(
            "company_id", flat=True
        )
    )
    subsidiaries = [
        c for c in Company.objects.filter(parent=company) if c.pk in visible and c.pk not in taken
    ]
    unity = vpb.unity_of_parent(company)
    initial = (
        {"start_year": unity.start_year, "members": [m.company_id for m in unity.members.all()]}
        if unity
        else {"start_year": dt.date.today().year}
    )
    form = FiscalUnityForm(request.POST or None, initial=initial, subsidiaries=subsidiaries)
    if request.method == "POST":
        if not request.tenant.is_account_admin:  # type: ignore[attr-defined]
            raise PermissionDenied("Only customer admins can set up a fiscal unity.")
        if "delete" in request.POST and unity:
            unity.delete()
            messages.success(request, "The fiscal unity was removed.")
            return redirect("corporate:vpb")
        if form.is_valid():
            with transaction.atomic():
                if unity is None:
                    unity = FiscalUnity.objects.create(
                        account_id=company.account_id,
                        parent=company,
                        start_year=form.cleaned_data["start_year"],
                    )
                else:
                    unity.start_year = form.cleaned_data["start_year"]
                    unity.save(update_fields=["start_year"])
                unity.members.all().delete()
                for member in form.cleaned_data["members"]:
                    FiscalUnityMember.objects.create(
                        account_id=company.account_id, unity=unity, company=member
                    )
            messages.success(request, f"{unity} saved.")
            return redirect("corporate:vpb")
    context = {"form": form, "unity": unity, "subsidiaries": subsidiaries}
    return shell(request, "corporate/vpb_unity.html", context, "vpb")


# --- Shareholders and dividends -----------------------------------------------


def _dividend(request: HttpRequest, pk: int) -> Dividend:
    """Load a dividend of the active company.

    Args:
        request: The current request.
        pk: Dividend id.

    Returns:
        The dividend.
    """
    return get_object_or_404(Dividend, pk=pk, company=request.company)  # type: ignore[attr-defined]


@company_view("dividends")
def dividends(request: HttpRequest) -> HttpResponse:
    """The shareholder register and the company's dividends.

    Args:
        request: GET.

    Returns:
        The dividends page.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        divs.sync_group_shareholder(company)
    today = dt.date.today()
    context = {
        "shareholders": Shareholder.objects.filter(company=company).select_related("holding"),
        "total_pct": divs.register_total(company),
        "dividends": Dividend.objects.filter(company=company),
        "free": divs.free_reserves(company, today),
        "today": today,
        "can_close": can_close(request),
    }
    return shell(request, "corporate/dividends.html", context, "dividends")


@company_view("dividends")
def shareholder_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Add or change a shareholder; POST ``delete`` removes one.

    Args:
        request: GET or POST.
        pk: Shareholder id when editing.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    row = (
        get_object_or_404(Shareholder, pk=pk, company=company)
        if pk
        else Shareholder(account_id=company.account_id, company=company)
    )
    others = [c for c in request.tenant.companies if c.pk != company.pk]  # type: ignore[attr-defined]
    form = ShareholderForm(request.POST or None, instance=row, companies=others)
    if request.method == "POST":
        if "delete" in request.POST and row.pk:
            try:
                with transaction.atomic():
                    row.delete()
            except RestrictedError:
                messages.error(request, "This shareholder received a booked dividend.")
            else:
                messages.success(request, f"{row.name} removed from the register.")
            return redirect("corporate:dividends")
        if form.is_valid():
            form.save()
            messages.success(request, f"{row.name} saved.")
            return redirect("corporate:dividends")
    return shell(
        request, "corporate/shareholder_form.html", {"form": form, "row": row}, "dividends"
    )


@company_view("dividends")
def dividend_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """Propose a new dividend, or change a draft; POST ``delete`` removes a draft.

    Args:
        request: GET or POST.
        pk: Dividend id when editing.

    Returns:
        The form, or a redirect after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    today = dt.date.today()
    if pk:
        dividend = _dividend(request, pk)
        if dividend.is_booked:
            messages.error(request, "Undo the booking before changing the dividend.")
            return redirect("corporate:dividend", pk)
    else:
        dividend = Dividend(
            account_id=company.account_id,
            company=company,
            fiscal_year=year_of(company, today) - 1,
            decision_date=today,
            payable_date=today,
            created_by=request.user,  # type: ignore[misc]
        )
    form = DividendForm(request.POST or None, instance=dividend)
    if request.method == "POST":
        if "delete" in request.POST and dividend.pk:
            dividend.delete()
            messages.success(request, f"Draft {dividend.number} deleted.")
            return redirect("corporate:dividends")
        if form.is_valid():
            with transaction.atomic():
                if not dividend.number:
                    dividend.number = divs.new_number(company, dividend.decision_date.year)
                form.save()
            return redirect("corporate:dividend", dividend.pk)
    context = {
        "form": form,
        "dividend": dividend,
        "free": divs.free_reserves(company, dividend.decision_date or today),
    }
    return shell(request, "corporate/dividend_form.html", context, "dividends")


@company_view("dividends")
def dividend_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """A dividend: the split per shareholder, checks, booking and the resolution.

    Args:
        request: GET.
        pk: Dividend id.

    Returns:
        The page.
    """
    dividend = _dividend(request, pk)
    shares = (
        list(dividend.shares.select_related("shareholder", "holding_entry"))
        if dividend.is_booked
        else divs.split(dividend)
    )
    context = {
        "d": dividend,
        "shares": shares,
        "problems": [] if dividend.is_booked else divs.check(dividend),
        "free": divs.free_reserves(dividend.company, dividend.decision_date),
        "tax_due": divs.tax_due_date(dividend),
        "can_close": can_close(request),
    }
    return shell(request, "corporate/dividend.html", context, "dividends")


@company_view("dividends")
@require_POST
def dividend_book(request: HttpRequest, pk: int) -> HttpResponse:
    """Book a draft dividend.

    Args:
        request: POST.
        pk: Dividend id.

    Returns:
        A redirect to the dividend.
    """
    _require_close(request)
    dividend = _dividend(request, pk)
    try:
        divs.book(dividend, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Dividend {dividend.number} booked.")
    return redirect("corporate:dividend", pk)


@company_view("dividends")
@require_POST
def dividend_undo(request: HttpRequest, pk: int) -> HttpResponse:
    """Reverse a booked dividend.

    Args:
        request: POST.
        pk: Dividend id.

    Returns:
        A redirect to the dividend.
    """
    _require_close(request)
    dividend = _dividend(request, pk)
    try:
        divs.undo(dividend, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Dividend {dividend.number} is a draft again.")
    return redirect("corporate:dividend", pk)


@company_view("dividends")
def dividend_resolution(request: HttpRequest, pk: int) -> HttpResponse:
    """Printable shareholders' and board resolution for a dividend.

    Args:
        request: GET.
        pk: Dividend id.

    Returns:
        The printable page.

    Raises:
        Http404: If the register is empty.
    """
    dividend = _dividend(request, pk)
    shareholders = list(Shareholder.objects.filter(company=dividend.company))
    if not shareholders:
        raise Http404("No shareholders in the register.")
    shares = (
        list(dividend.shares.select_related("shareholder"))
        if dividend.is_booked
        else divs.split(dividend)
    )
    context = {
        "d": dividend,
        "company": dividend.company,
        "shares": shares,
        "shareholders": shareholders,
        "free": divs.free_reserves(dividend.company, dividend.decision_date),
    }
    return render(request, "corporate/resolution_print.html", context)
