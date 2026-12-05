"""Admin-console page with Generate and Delete buttons for demo data."""

from __future__ import annotations

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from ledgerax.demo import jobs
from ledgerax.demo.services import (
    DEMO_PASSWORD,
    demo_counts,
    purge_demo,
    seed_demo,
)


def _require_enabled() -> None:
    """Hide the demo tools entirely where they are disabled.

    Raises:
        Http404: If demo tools are disabled in this environment.
    """
    if not settings.LEDGERAX_DEMO_TOOLS_ENABLED or settings.LEDGERAX_ENV == "prod":
        raise Http404("Demo tools are disabled")


def _started_message(what: str) -> str:
    """Tell the admin a job started, or finished when it ran inline.

    Args:
        what: The job, e.g. "Generating demo data".

    Returns:
        The message.
    """
    job = jobs.last_job()
    if job is not None and not job.running:
        return job.summary
    return f"{what} in the background. This page refreshes until it has finished."


@staff_member_required
def demo_tools(request: HttpRequest) -> HttpResponse:
    """Show current demo-data counts and the Generate / Delete buttons.

    Args:
        request: Request from a staff user.

    Returns:
        The demo tools page inside the admin console.
    """
    _require_enabled()
    context = {
        **admin.site.each_context(request),
        "title": "Demo data",
        "counts": demo_counts(),
        "job": jobs.last_job(),
        "password": DEMO_PASSWORD,
    }
    return render(request, "demo/tools.html", context)


@staff_member_required
@require_POST
def generate(request: HttpRequest) -> HttpResponse:
    """Create demo accounts, each with its own customer admin.

    Args:
        request: POST with ``accounts`` (1-50).

    Returns:
        A redirect back to the demo tools page.
    """
    _require_enabled()
    try:
        n = int(request.POST.get("accounts", "3"))
    except ValueError:
        n = 0
    if not 1 <= n <= 50:
        messages.error(request, "Enter a number of accounts from 1 to 50.")
        return redirect("demo:tools")
    try:
        jobs.start(f"Generate {n} demo account{'s' if n != 1 else ''}", lambda: seed_demo(n))
    except jobs.JobRunningError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _started_message("Generating demo data"))
    return redirect("demo:tools")


@staff_member_required
@require_POST
def delete(request: HttpRequest) -> HttpResponse:
    """Delete all demo data.

    Args:
        request: POST from a staff user.

    Returns:
        A redirect back to the demo tools page.
    """
    _require_enabled()
    try:
        jobs.start("Delete all demo data", purge_demo)
    except jobs.JobRunningError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _started_message("Deleting demo data"))
    return redirect("demo:tools")
