"""Audit file screen: download a financial year as XAF for the accountant or tax office."""

from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import Http404, HttpRequest, HttpResponse

from ledgerax.books import audit_file, year_end
from ledgerax.books.chart import ensure_chart
from ledgerax.core import audit
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.web.access import company_view, shell


@company_view("ledger")
def audit_files(request: HttpRequest) -> HttpResponse:
    """List the financial years that can be downloaded as an audit file.

    Args:
        request: GET.

    Returns:
        The Audit file page.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        years = year_end.fiscal_years(company)
    rows = [
        {"fy": fy, **audit_file.year_entries(fy).aggregate(entries=Count("pk"))} for fy in years
    ]
    context = {"rows": rows, "version": audit_file.VERSION}
    return shell(request, "books/audit_files.html", context, "ledger")


@company_view("ledger")
def audit_file_download(request: HttpRequest, year: int) -> HttpResponse:
    """Download one year as an audit file, and record who took it.

    Everyone who may read the ledger may download it, read-only roles
    included. A "log in as" session may not: support has no need for a full
    copy of a customer's books.

    Args:
        request: GET; ``?closing=1`` includes the year-end closing entry.
        year: Start year of the financial year.

    Returns:
        The XML file.

    Raises:
        PermissionDenied: In a read-only "log in as" session.
        Http404: If the company has no such financial year.
    """
    if getattr(request, "login_as", None):
        raise PermissionDenied("The audit file can't be downloaded in a read-only session.")
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    fy = next((fy for fy in year_end.fiscal_years(company) if fy.year == year), None)
    if fy is None:
        raise Http404("No such financial year")
    result = audit_file.build(fy, include_closing=request.GET.get("closing") == "1")
    audit.record(
        "export.audit_file",
        obj=fy,
        summary=f"Downloaded the audit file (XAF {audit_file.VERSION}) of {fy} of {company}",
        changes={"entries": result.entries, "lines": result.lines, "total": str(result.total)},
    )
    return HttpResponse(
        result.content,
        content_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{result.filename}"'},
    )
