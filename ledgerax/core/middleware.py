"""Middleware that must run before anything else."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from ledgerax.core.views import healthz


class HealthCheckMiddleware:
    """Answer ``/healthz`` before host validation and sessions.

    The AWS load balancer calls the health check with the task's private IP
    as Host header, which is not in ``ALLOWED_HOSTS``. Answering here keeps
    host validation strict for every other URL.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Short-circuit the health check; pass everything else on.

        Args:
            request: The incoming request.

        Returns:
            The health response, or the next middleware's response.
        """
        if request.path_info == "/healthz":
            return healthz(request)
        return self.get_response(request)


#: The CloudWatch Logs metric filter on staging matches this exact text.
ACTIVITY_MARKER = "LEDGERAX_ACTIVITY"
activity_logger = logging.getLogger("ledgerax.activity")


class ActivitySignalMiddleware:
    """Staging only: log that a signed-in person is using the app.

    Staging sleeps (no web tasks, database stopped) when nobody has used it
    for a while; see ``docs/operations/staging-sleep.md``. A metric filter
    counts these log lines. Health checks, bots and the sign-in page do not
    sign in, so they never keep staging awake. At most one line a minute per
    process keeps the logs small. Off unless ``LEDGERAX_ACTIVITY_SIGNAL``.
    """

    interval_seconds = 60

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        # -inf, not 0: time.monotonic() counts from boot, so on a machine that
        # started less than a minute ago 0 would swallow the first signal.
        self.last_signal = float("-inf")

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Log the activity marker for signed-in requests (throttled).

        Args:
            request: The incoming request.

        Returns:
            The next middleware's response.
        """
        if settings.LEDGERAX_ACTIVITY_SIGNAL and request.user.is_authenticated:
            now = time.monotonic()
            if now - self.last_signal >= self.interval_seconds:
                self.last_signal = now
                activity_logger.info(ACTIVITY_MARKER)
        return self.get_response(request)
