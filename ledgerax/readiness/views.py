"""Screens of the readiness score: tick off a point, missing proof, the accountant pack."""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from ledgerax.books.chart import ensure_chart
from ledgerax.books.models import FiscalYear
from ledgerax.books.year_end import fiscal_year, fiscal_years
from ledgerax.core import audit
from ledgerax.readiness import accountant_pack as pack
from ledgerax.readiness import services
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.web.access import company_view, shell


def _year(request: HttpRequest, year: int) -> FiscalYear:
    """The active company's financial year.

    Args:
        request: The current request.
        year: Start year.

    Returns:
        The year, created on first use.
    """
    with system_setup():
        return fiscal_year(request.company, year)  # type: ignore[attr-defined]


@company_view("year-end")
@require_POST
def mark(request: HttpRequest, year: int) -> HttpResponse:
    """Tick off private use or the hours criterion, or take the tick away.

    Args:
        request: POST with ``item``, ``state`` (empty removes the mark) and
            optional ``back`` (``move`` to return to Move to a BV).
        year: Start year.

    Returns:
        A redirect to the screen the panel was on.
    """
    try:
        row = services.mark(
            _year(request, year),
            request.POST.get("item", ""),
            request.POST.get("state", ""),
            request.user,  # type: ignore[arg-type]
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{row}." if row else "The tick was removed.")
    if request.POST.get("back") == "move":
        return redirect("owner:conversion")
    return redirect("books:year", year)


@company_view("year-end")
def missing_proof(request: HttpRequest, year: int) -> HttpResponse:
    """List the bills and expenses of a year that have no file attached.

    Args:
        request: GET.
        year: Start year.

    Returns:
        The page.
    """
    fy = _year(request, year)
    bills, expenses = services.missing_proof(fy)
    context = {"fy": fy, "bills": bills, "expenses": expenses}
    return shell(request, "readiness/missing_proof.html", context, "year-end")


@company_view("year-end")
def accountant_pack(request: HttpRequest, year: int) -> HttpResponse:
    """Download the accountant pack of a year, and record who took it.

    Args:
        request: GET.
        year: Start year of the financial year.

    Returns:
        The zip file.

    Raises:
        PermissionDenied: For people who are not an owner, accountant or
            customer admin, and in a "log in as" session.
        Http404: If the company has no such financial year.
    """
    if not pack.may_download(request):
        raise PermissionDenied("Only owners, accountants and admins can download the pack.")
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        ensure_chart(company)
        fy = next((fy for fy in fiscal_years(company) if fy.year == year), None)
    if fy is None:
        raise Http404("No such financial year")
    result = pack.build_pack(fy, timezone.localdate())
    audit.record(
        "export.accountant_pack",
        obj=fy,
        summary=f"Downloaded the accountant pack of {fy} of {company}",
        changes={"year": fy.year, "files": len(result.files)},
    )
    return HttpResponse(
        result.content,
        content_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{result.filename}"'},
    )
