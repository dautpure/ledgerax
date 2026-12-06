"""Screens of the help center (``/help/``) and the academy (``/academy/``).

Both are open to every signed-in user, with or without an active company:
help is about how Ledgerax works, not about anyone's data.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from ledgerax.helpcenter.content import library
from ledgerax.web.access import shell


@login_required
def help_index(request: HttpRequest) -> HttpResponse:
    """List the help pages by section, or search help and academy.

    With ``?q=`` the page shows search results; an HTMX request (typing in
    the search box) gets only the results list.

    Args:
        request: The current request.

    Returns:
        The help center home or the search results.
    """
    lib = library()
    query = request.GET.get("q", "").strip()[:100]
    hits = lib.search(query) if query else []
    context = {"query": query, "hits": hits, "sections": lib.sections(), "courses": lib.courses}
    if getattr(request, "htmx", False) and request.headers.get("HX-Target") == "help-results":
        return render(request, "helpcenter/_results.html", context)
    return shell(request, "helpcenter/index.html", context, "help")


@login_required
def help_page(request: HttpRequest, slug: str) -> HttpResponse:
    """Show one help page with its contents list and related courses.

    Args:
        request: The current request.
        slug: Help page slug.

    Returns:
        The page.

    Raises:
        Http404: For an unknown page.
    """
    lib = library()
    page = lib.pages.get(slug)
    if page is None:
        raise Http404("No such help page.")
    siblings = dict(lib.sections()).get(page.section, [])
    context = {"page": page, "siblings": siblings, "courses": lib.courses_for_page(slug)}
    return shell(request, "helpcenter/page.html", context, "help")


@login_required
def academy(request: HttpRequest) -> HttpResponse:
    """List the academy courses.

    Args:
        request: The current request.

    Returns:
        The academy home.
    """
    return shell(request, "helpcenter/academy.html", {"courses": library().courses}, "academy")


@login_required
def course(request: HttpRequest, slug: str) -> HttpResponse:
    """Show a course introduction and its lessons.

    Args:
        request: The current request.
        slug: Course slug.

    Returns:
        The course page.

    Raises:
        Http404: For an unknown course.
    """
    lib = library()
    found = lib.course(slug)
    if found is None:
        raise Http404("No such course.")
    pages = [lib.pages[s] for s in found.help_pages if s in lib.pages]
    return shell(request, "helpcenter/course.html", {"course": found, "pages": pages}, "academy")


@login_required
def lesson(request: HttpRequest, slug: str, lesson: str) -> HttpResponse:
    """Show one lesson with links to the previous and next lesson.

    Args:
        request: The current request.
        slug: Course slug.
        lesson: Lesson slug.

    Returns:
        The lesson page.

    Raises:
        Http404: For an unknown course or lesson.
    """
    found = library().course(slug)
    lessons = list(found.lessons) if found else []
    index = next((i for i, item in enumerate(lessons) if item.slug == lesson), None)
    if found is None or index is None:
        raise Http404("No such lesson.")
    context = {
        "course": found,
        "lesson": lessons[index],
        "previous": lessons[index - 1] if index > 0 else None,
        "next": lessons[index + 1] if index + 1 < len(lessons) else None,
    }
    return shell(request, "helpcenter/lesson.html", context, "academy")
