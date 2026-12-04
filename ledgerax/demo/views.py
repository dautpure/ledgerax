"""Admin-console page with Generate and Delete buttons for demo data."""

from __future__ import annotations

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from ledgerax.demo.services import DemoToolsDisabledError, demo_counts, purge_demo, seed_demo


def _require_enabled() -> None:
    """Hide the demo tools entirely where they are disabled.

    Raises:
        Http404: If demo tools are disabled in this environment.
    """
    if not settings.LEDGERAX_DEMO_TOOLS_ENABLED or settings.LEDGERAX_ENV == "prod":
        raise Http404("Demo tools are disabled")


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
    }
    return render(request, "demo/tools.html", context)


@staff_member_required
@require_POST
def generate(request: HttpRequest) -> HttpResponse:
    """Create demo accounts, optionally making the current user their admin.

    Args:
        request: POST with ``accounts`` (1-50) and optional ``add_me``.

    Returns:
        A redirect back to the demo tools page.
    """
    _require_enabled()
    try:
        n = int(request.POST.get("accounts", "3"))
        summary = seed_demo(n, admin_user=request.user if request.POST.get("add_me") else None)  # type: ignore[arg-type]
    except (ValueError, DemoToolsDisabledError) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request, f"Generated {summary}. Demo users sign in with password ledgerax-demo."
        )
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
        summary = purge_demo()
    except DemoToolsDisabledError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Deleted {summary}.")
    return redirect("demo:tools")
