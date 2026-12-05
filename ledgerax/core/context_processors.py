"""Template context shared by every page."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest


def ledgerax(request: HttpRequest) -> dict[str, Any]:
    """Expose the tenant, environment, version and any read-only session to templates.

    Args:
        request: The current request.

    Returns:
        ``tenant``, ``login_as``, ``ledgerax_env``, ``ledgerax_version``,
        ``demo_tools_enabled`` and ``platform_login_as_enabled``.
    """
    return {
        "tenant": getattr(request, "tenant", None),
        "login_as": getattr(request, "login_as", None),
        "platform_login_as_enabled": settings.LEDGERAX_PLATFORM_LOGIN_AS,
        "ledgerax_env": settings.LEDGERAX_ENV,
        "ledgerax_version": settings.LEDGERAX_VERSION,
        "demo_tools_enabled": settings.LEDGERAX_DEMO_TOOLS_ENABLED,
    }
