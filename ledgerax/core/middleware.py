"""Middleware that must run before anything else."""

from __future__ import annotations

from collections.abc import Callable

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
