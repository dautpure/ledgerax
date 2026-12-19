"""Processes screens: the page, a process's detail panel, the timeline and sidebar panels."""

from __future__ import annotations

import datetime as dt
from typing import Any
from urllib.parse import urlencode

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from ledgerax.compliance.calendar import sync_calendar
from ledgerax.compliance.timeline import build_timeline, clamp_range
from ledgerax.processes.registry import section_by_slug, section_slug
from ledgerax.processes.services import Board, build_board, month_rows, parse_month
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.web.access import company_view, shell

#: Tabs of the Processes page, as ``(key, label)``.
TABS = (
    ("all", "All"),
    ("action", "Needs action"),
    ("done", "Done this year"),
    ("soon", "Coming soon"),
)


def _board(request: HttpRequest, today: dt.date) -> Board:
    """Bring the calendar up to date and build the board for the active company.

    Args:
        request: The current request (``request.company`` set).
        today: Local date.

    Returns:
        The board.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        sync_calendar(company, today)
    tenant = request.tenant  # type: ignore[attr-defined]
    return build_board(company, tenant.modules, today, sees_payroll=tenant.sees_payroll)


def _timeline_context(request: HttpRequest, board: Board, today: dt.date) -> dict[str, Any]:
    """The process timeline and the list of the chosen month.

    Query parameters ``back`` and ``ahead`` set the years around the current
    one; ``month`` (``YYYY-MM``) the month listed under the bar.

    Args:
        request: The current request.
        board: The board, for which processes apply.
        today: Local date.

    Returns:
        Template context.
    """
    company = request.company  # type: ignore[attr-defined]
    back, ahead = clamp_range(request.GET.get("back"), request.GET.get("ahead"))
    timeline = build_timeline(company, today, back, ahead)
    month = parse_month(request.GET.get("month"), today)
    if not timeline.first <= month <= timeline.last:
        month = today.replace(day=1)
    rows = month_rows(timeline, month, {r.process.code for r in board.rows})
    overdue_before = sum(1 for r in rows if r.item.due_date < month)
    return {
        "timeline": timeline,
        "month": month,
        "month_rows": rows,
        "overdue_before": overdue_before,
        "range_query": urlencode({"back": back, "ahead": ahead}),
    }


def _page(request: HttpRequest, open_code: str = "") -> HttpResponse:
    """Render the Processes page, with a process's panel open if asked.

    Args:
        request: GET.
        open_code: Code of the process whose panel starts open.

    Returns:
        The page.

    Raises:
        Http404: For a process that does not apply to the company.
    """
    today = timezone.localdate()
    board = _board(request, today)
    open_row = board.find(open_code) if open_code else None
    if open_code and open_row is None:
        raise Http404("No such process for this company.")
    show = request.GET.get("show", "all")
    context = {
        "board": board,
        "today": today,
        "tabs": TABS,
        "show": show if show in dict(TABS) else "all",
        "open_row": open_row,
        **_timeline_context(request, board, today),
    }
    return shell(request, "processes/index.html", context, "processes")


@company_view("processes")
def index(request: HttpRequest) -> HttpResponse:
    """The Processes page: what this company has to do, when, and where.

    Args:
        request: GET; ``show`` picks the tab (all, action, done, soon).

    Returns:
        The page.
    """
    return _page(request)


@company_view("processes")
def detail(request: HttpRequest, code: str) -> HttpResponse:
    """One process's panel: what it is, the document, the steps and its dates.

    Args:
        request: GET. With HTMX only the panel is returned.
        code: Process code.

    Returns:
        The panel, or the whole page with the panel open.

    Raises:
        Http404: For a process that does not apply to the company.
    """
    if not request.headers.get("HX-Request"):
        return _page(request, code)
    today = timezone.localdate()
    row = _board(request, today).find(code)
    if row is None:
        raise Http404("No such process for this company.")
    return shell(request, "processes/_panel.html", {"row": row, "today": today}, "processes")


@company_view("processes")
def timeline(request: HttpRequest) -> HttpResponse:
    """The process timeline card on its own, for month clicks and Earlier / Later (HTMX).

    Args:
        request: GET with ``back``, ``ahead`` and ``month``.

    Returns:
        The card, or a redirect to the page for a normal page load.
    """
    if not request.headers.get("HX-Request"):
        return redirect(f"{reverse('processes:index')}?{request.GET.urlencode()}#timeline")
    today = timezone.localdate()
    board = _board(request, today)
    context = {"today": today, **_timeline_context(request, board, today)}
    return shell(request, "processes/_timeline.html", context, "processes")


@company_view("processes")
def section(request: HttpRequest, slug: str) -> HttpResponse:
    """The sidebar's "Processes in this section" panel (HTMX).

    Args:
        request: GET.
        slug: Section slug, e.g. ``accounting``.

    Returns:
        The panel, or a redirect to that section of the page for a normal page load.

    Raises:
        Http404: For an unknown section.
    """
    title = section_by_slug(slug)
    if title is None:
        raise Http404("No such section.")
    if not request.headers.get("HX-Request"):
        return redirect(f"{reverse('processes:index')}#section-{section_slug(title)}")
    today = timezone.localdate()
    board = _board(request, today)
    block = next((s for s in board.sections if s.title == title), None)
    return shell(
        request,
        "processes/_section_panel.html",
        {"title": title, "block": block, "today": today},
        "processes",
    )
