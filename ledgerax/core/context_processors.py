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
        ``demo_tools_enabled``, ``platform_login_as_enabled``,
        ``signup_open`` and ``staging_power_url`` (staging only: the
        "Sleep staging" button posts there).
    """
    return {
        "tenant": getattr(request, "tenant", None),
        "login_as": getattr(request, "login_as", None),
        "platform_login_as_enabled": settings.LEDGERAX_PLATFORM_LOGIN_AS,
        "ledgerax_env": settings.LEDGERAX_ENV,
        "ledgerax_version": settings.LEDGERAX_VERSION,
        "demo_tools_enabled": settings.LEDGERAX_DEMO_TOOLS_ENABLED,
        "signup_open": signup_open(),
        "staging_power_url": settings.LEDGERAX_STAGING_POWER_URL,
    }


def signup_open() -> bool:
    """Tell whether people may sign up themselves at ``/signup/``.

    Self sign-up uses Ledgerax passwords, so it is only offered with local
    sign-in; with Amazon Cognito, sign-up moves to Cognito in a later step.

    Returns:
        True when the sign-up page is available.
    """
    return bool(settings.LEDGERAX_SIGNUP_ENABLED and settings.LEDGERAX_AUTH_MODE == "local")
