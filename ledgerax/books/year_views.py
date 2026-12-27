"""Year-end screens: financial years, closing and reopening, the annual accounts draft."""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from ledgerax.books import annual_accounts, year_end
from ledgerax.books.models import FiscalYear
from ledgerax.books.posting import PostingError
from ledgerax.core import audit
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.web.access import can_write, company_view, shell
from ledgerax.web.forms import DateInput, StyledFormMixin

#: Roles that may close, reopen and record adoption (members may not).
YEAR_END_ROLES = frozenset({"owner", "accountant", "admin"})


def can_close(request: HttpRequest) -> bool:
    """Whether the user may close and reopen years in the active company.

    Args:
        request: The current request.

    Returns:
        True for owners, accountants and customer admins with write access.
    """
    return can_write(request) and request.tenant.role in YEAR_END_ROLES  # type: ignore[attr-defined]


def _require_close(request: HttpRequest) -> None:
    """Refuse a year-end action to users who may not do it.

    Args:
        request: The current request.

    Raises:
        PermissionDenied: For members and read-only users.
    """
    if not can_close(request):
        raise PermissionDenied("Only owners, accountants and admins can close a year.")


def _year(request: HttpRequest, year: int) -> FiscalYear:
    """The active company's financial year, created on first view.

    Args:
        request: The current request.
        year: Start year.

    Returns:
        The financial year.
    """
    with system_setup():
        return year_end.fiscal_year(request.company, year)  # type: ignore[attr-defined]


@company_view("year-end")
def years(request: HttpRequest) -> HttpResponse:
    """List the company's financial years with result, status, adoption and filing.

    Args:
        request: GET.

    Returns:
        The year-end page.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        rows = [
            {"fy": fy, "result": year_end.net_result(company, fy.start, fy.end)}
            for fy in year_end.fiscal_years(company)
        ]
    from ledgerax.readiness.accountant_pack import may_download

    context = {
        "rows": rows,
        "is_owner": year_end.is_owner_business(company),
        "may_download_pack": may_download(request),
    }
    return shell(request, "books/years.html", context, "year-end")


class FilingForm(StyledFormMixin, forms.Form):
    """Adoption and KvK filing dates of a closed year."""

    adopted_on = forms.DateField(
        label="Adopted by the shareholders on",
        required=False,
        widget=DateInput(),
        help_text="For a sole shareholder who is also director, signing the accounts adopts them.",
    )
    kvk_filed_on = forms.DateField(
        label="Filed with the KvK on",
        required=False,
        widget=DateInput(),
        help_text="Within 8 days after adoption.",
    )


@company_view("year-end")
def year_detail(request: HttpRequest, year: int) -> HttpResponse:
    """One financial year: checklist, result, close or reopen, adoption and filing.

    Args:
        request: GET, or POST with the filing form.
        year: Start year.

    Returns:
        The year page, or a redirect after saving.
    """
    fy = _year(request, year)
    form = FilingForm(
        request.POST or None,
        initial={"adopted_on": fy.adopted_on, "kvk_filed_on": fy.kvk_filed_on},
    )
    if request.method == "POST":
        _require_close(request)
        if form.is_valid():
            try:
                year_end.record_filing(fy, **form.cleaned_data)
            except PostingError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Adoption and filing dates for {fy} saved.")
                return redirect("books:year", year)
    company = request.company  # type: ignore[attr-defined]
    from ledgerax.corporate.models import Dividend, VpbEstimate
    from ledgerax.fixedassets.models import DepreciationRun, FixedAsset
    from ledgerax.modules.rules import FILES_ACCOUNTS
    from ledgerax.readiness.accountant_pack import may_download
    from ledgerax.readiness.services import check_year

    owner = year_end.is_owner_business(company)
    readiness = check_year(fy)
    vpb = VpbEstimate.objects.filter(company=company, year=fy.year).first()
    # A stichting pays Vpb only on a business it runs, so it follows the module;
    # Vpb that was booked before stays visible.
    has_vpb = request.tenant.modules.has("vpb")  # type: ignore[attr-defined]
    context = {
        "readiness": readiness,
        "may_download_pack": may_download(request),
        "is_owner": owner,
        "files_accounts": company.legal_form in FILES_ACCOUNTS,
        "equity_account": "0700 Owner's capital" if owner else "0600 Other reserves",
        "has_assets": FixedAsset.objects.filter(company=company, purchase_date__lte=fy.end)
        .exclude(disposed_on__lt=fy.start)
        .exists(),
        "depreciation": DepreciationRun.objects.filter(company=company, year=fy.year).first(),
        "fy": fy,
        "result": year_end.net_result(company, fy.start, fy.end),
        "blockers": year_end.close_blockers(fy),
        "open_quarters": year_end.open_vat_quarters(fy),
        "vpb": vpb,
        "shows_vpb": has_vpb or bool(vpb and vpb.provision_entry_id),
        "dividends": Dividend.objects.filter(company=company, fiscal_year=fy.year),
        "form": form,
        "can_close": can_close(request),
        "years": FiscalYear.objects.filter(company=company)[:8],
    }
    return shell(request, "books/year.html", context, "year-end")


@company_view("year-end")
@require_POST
def year_close(request: HttpRequest, year: int) -> HttpResponse:
    """Close a year: book the result to other reserves and lock it.

    With open points in the readiness score, the person must have ticked the
    box under the list of them; the points they accepted go into the audit log.

    Args:
        request: POST with ``accept`` (the box) and ``seen`` (which list was shown).
        year: Start year.

    Returns:
        A redirect to the year.
    """
    _require_close(request)
    from ledgerax.readiness.services import check_year

    fy = _year(request, year)
    readiness = check_year(fy)
    if not readiness.is_complete and not fy.is_closed:
        if not request.POST.get("accept"):
            messages.error(request, "Tick the box under the open points to close the year anyway.")
            return redirect("books:year", year)
        if request.POST.get("seen") != readiness.fingerprint:
            messages.error(request, "The open points changed. Look at the list again, then close.")
            return redirect("books:year", year)
    try:
        year_end.close_year(fy, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        if not readiness.is_complete:
            audit.record(
                "year.close_with_open_points",
                obj=fy,
                summary=f"Closed {fy} with {readiness.ready} of {readiness.total} checks ready",
                changes={i.title: i.detail for i in readiness.warnings},
            )
        target = year_end.equity_target(request.company)  # type: ignore[attr-defined]
        messages.success(request, f"{fy} is closed. The result is in {target.code} {target.name}.")
    return redirect("books:year", year)


@company_view("year-end")
@require_POST
def year_reopen(request: HttpRequest, year: int) -> HttpResponse:
    """Reopen a closed year whose accounts were not adopted yet.

    Args:
        request: POST.
        year: Start year.

    Returns:
        A redirect to the year.
    """
    _require_close(request)
    fy = _year(request, year)
    try:
        year_end.reopen_year(fy, request.user)  # type: ignore[arg-type]
    except PostingError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{fy} is open again; the closing entry was reversed.")
    return redirect("books:year", year)


@company_view("year-end")
def accounts_draft(request: HttpRequest, year: int) -> HttpResponse:
    """The draft annual accounts: balance sheet and profit and loss with comparatives.

    ``?print=1`` shows a printable A4 version without the app shell.

    Args:
        request: GET.
        year: Start year.

    Returns:
        The annual accounts page.
    """
    fy = _year(request, year)
    company = request.company  # type: ignore[attr-defined]
    context = {
        "fy": fy,
        "aa": annual_accounts.build(fy),
        "company": company,
        "is_owner": year_end.is_owner_business(company),
    }
    if request.GET.get("print"):
        return render(request, "books/annual_accounts_print.html", context)
    return shell(request, "books/annual_accounts.html", context, "year-end")
