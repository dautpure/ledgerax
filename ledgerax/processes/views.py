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
from ledgerax.processes import documents, lists
from ledgerax.processes.models import ProcessFolder
from ledgerax.processes.registry import section_by_slug, section_slug
from ledgerax.processes.services import (
    Board,
    build_board,
    month_rows,
    parse_month,
    year_strip,
)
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


def my_root(request: HttpRequest) -> ProcessFolder:
    """The user's "My processes" folder; not saved during a read-only "log in as".

    Args:
        request: The current request.

    Returns:
        The root folder.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    create = not getattr(request, "login_as", None)
    return lists.root_for(request.user, tenant.account, create=create)  # type: ignore[arg-type]


def explorer_context(request: HttpRequest, board: Board) -> dict[str, Any]:
    """The process folders flyout: My processes and the standard folders.

    Args:
        request: GET; ``folder`` is the open folder (``sec-<slug>`` or ``my-<id>``).
        board: The board.

    Returns:
        Template context with ``my`` (the tree) and ``folder`` (the key).
    """
    rows = {r.process.code: r for r in board.rows}
    return {
        "my": lists.build_tree(my_root(request), rows),
        "folder": request.GET.get("folder", ""),
        "open_ids": set(),
        "may_edit_lists": not getattr(request, "login_as", None),
    }


def _folder_context(context: dict[str, Any], board: Board, today: dt.date) -> str:
    """Fill in the chosen folder: a standard section or one of the user's folders.

    Args:
        context: Page context with ``folder`` and ``my``; extended in place.
        board: The board.
        today: Local date.

    Returns:
        Which content to show: ``overview``, ``section`` or ``mine``.

    Raises:
        Http404: For an unknown folder or one that is not the user's.
    """
    key = context["folder"]
    if key.startswith("sec-"):
        title = section_by_slug(key[4:])
        block = next((b for b in board.sections if b.title == title), None)
        if block is None:
            raise Http404("No such folder.")
        context.update(section_block=block, strip=year_strip(block.rows, today))
        return "section"
    if key.startswith("my-"):
        try:
            node = context["my"].find(int(key[3:]))
        except ValueError:
            node = None
        if node is None:
            raise Http404("No such folder.")
        path = context["my"].path(node.folder.pk)
        context.update(
            node=node,
            crumbs=path[1:-1],
            open_ids={n.folder.pk for n in path},
            strip=year_strip(node.all_rows(), today),
        )
        return "mine"
    return "overview"


def _page(request: HttpRequest, open_code: str = "") -> HttpResponse:
    """Render the Processes page, with a process's panel open if asked.

    Args:
        request: GET; ``folder`` opens a folder instead of the overview.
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
    context: dict[str, Any] = {
        "board": board,
        "today": today,
        "tabs": TABS,
        "show": show if show in dict(TABS) else "all",
        "open_row": open_row,
        **explorer_context(request, board),
    }
    context["view"] = _folder_context(context, board, today)
    if context["view"] == "overview":
        context.update(_timeline_context(request, board, today))
    if open_row is not None:
        context.update(_panel_context(request, open_row.process.code, board))
    return shell(request, "processes/index.html", context, "processes")


def _panel_context(request: HttpRequest, code: str, board: Board) -> dict[str, Any]:
    """The documents a process made, for its panel.

    Args:
        request: The current request.
        code: Process code.
        board: The board.

    Returns:
        Template context with ``doc_periods``.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    files = documents.visible(
        request.company,  # type: ignore[attr-defined]
        [r.process.code for r in board.rows],
        sees_payroll=tenant.sees_payroll,
    )
    return {
        "doc_periods": documents.for_panel(files, code),
        "may_edit_lists": not getattr(request, "login_as", None),
    }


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
    board = _board(request, today)
    row = board.find(code)
    if row is None:
        raise Http404("No such process for this company.")
    context = {"row": row, "today": today, **_panel_context(request, code, board)}
    return shell(request, "processes/_panel.html", context, "processes")


@company_view("processes")
def explorer(request: HttpRequest) -> HttpResponse:
    """The process folders flyout, opened from "Processes" in the sidebar (HTMX).

    Args:
        request: GET; ``folder`` is the folder open on the page, if any.

    Returns:
        The flyout, or the Processes page for a normal page load.
    """
    if not request.headers.get("HX-Request"):
        return redirect("processes:index")
    board = _board(request, timezone.localdate())
    context = {"board": board, **explorer_context(request, board)}
    key = context["folder"]
    if key.startswith("my-") and key[3:].isdigit():
        context["open_ids"] = {n.folder.pk for n in context["my"].path(int(key[3:]))}
    context["back"] = request.headers.get("HX-Current-URL") or reverse("processes:index")
    on_page = context["back"].split("?")[0].endswith("/processes/")
    context["view"] = "overview" if on_page and not context["folder"] else ""
    return shell(request, "processes/_explorer.html", context, "processes")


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


@company_view("documents")
def by_process(request: HttpRequest) -> HttpResponse:
    """Documents → By process: every generated document, by section, process, year and period.

    Args:
        request: GET with optional ``process``, ``year`` and ``period``.

    Returns:
        The page.
    """
    today = timezone.localdate()
    board = _board(request, today)
    tenant = request.tenant  # type: ignore[attr-defined]
    files = documents.visible(
        request.company,  # type: ignore[attr-defined]
        [r.process.code for r in board.rows],
        sees_payroll=tenant.sees_payroll,
    )
    sections = documents.tree(files)
    code = request.GET.get("process", "")
    period = request.GET.get("period", "")
    year = request.GET.get("year", "") or period[:4]
    chosen = next((p for s in sections for p in s.processes if p.process.code == code), None)
    if chosen is None and sections:
        chosen = sections[0].processes[0]
        year = period = ""
    if chosen is not None and not year and chosen.years:
        year = chosen.years[0].year
    year_node = next((y for y in chosen.years if y.year == year), None) if chosen else None
    if year_node is not None and not period and year_node.periods:
        period = year_node.periods[0].code
    docs = []
    if chosen is not None and period:
        docs = documents.documents(files.filter(process=chosen.process.code, period=period))
    context = {
        "sections": sections,
        "chosen": chosen,
        "year": year,
        "period": period,
        "period_label": documents.period_label(period) if period else "",
        "docs": docs,
        "total": files.count(),
    }
    return shell(request, "processes/documents.html", context, "documents")
