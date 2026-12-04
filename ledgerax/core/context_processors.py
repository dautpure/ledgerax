"""Template context shared by every page."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest


def ledgerax(request: HttpRequest) -> dict[str, Any]:
    """Expose the tenant, environment and version to templates.

    Args:
        request: The current request.

    Returns:
        ``tenant``, ``ledgerax_env``, ``ledgerax_version`` and
        ``demo_tools_enabled``.
    """
    return {
        "tenant": getattr(request, "tenant", None),
        "ledgerax_env": settings.LEDGERAX_ENV,
        "ledgerax_version": settings.LEDGERAX_VERSION,
        "demo_tools_enabled": settings.LEDGERAX_DEMO_TOOLS_ENABLED,
    }
