"""Screens of the readiness score: tick off a point, and the list of missing proof."""

from __future__ import annotations

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from ledgerax.books.models import FiscalYear
from ledgerax.books.year_end import fiscal_year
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
