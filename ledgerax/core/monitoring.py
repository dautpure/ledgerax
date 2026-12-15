"""Platform health: request timings and server errors for the platform overview.

Two small platform tables feed the overview at ``/platform/``:

* :class:`~ledgerax.core.models.RequestStat`: requests, errors and response
  times per hour. :class:`RequestMonitorMiddleware` counts in memory and
  writes one upsert per process at most every ``LEDGERAX_MONITOR_FLUSH_SECONDS``
  (default 30), so measuring adds no database write to a normal request.
* :class:`~ledgerax.core.models.ErrorEvent`: one row per unhandled error,
  written from Django's ``got_request_exception`` signal.

Both use plain SQL or run outside the tenant context, so they also work during
a read-only "log in as" session. Rows older than :data:`KEEP_DAYS` are pruned.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.signals import got_request_exception
from django.db import connection
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Requests slower than this count as slow.
SLOW_MS = 1000
#: Days of statistics and errors kept.
KEEP_DAYS = 90
#: Paths never measured: static files and the load balancer's health check.
SKIP_PREFIXES = ("/static/", "/healthz", "/favicon")


@dataclass
class _Bucket:
    """Counters for one hour and area, kept in memory until flushed.

    Attributes:
        requests: Requests answered.
        server_errors: 5xx responses.
        client_errors: 4xx responses.
        slow: Slow requests.
        total_ms: Sum of response times.
        max_ms: Slowest response.
    """

    requests: int = 0
    server_errors: int = 0
    client_errors: int = 0
    slow: int = 0
    total_ms: int = 0
    max_ms: int = 0


_lock = threading.Lock()
_buckets: dict[tuple[dt.datetime, str], _Bucket] = {}
_last_flush = time.monotonic()
_last_prune = 0.0

_UPSERT = """
INSERT INTO core_requeststat
    (hour, area, requests, server_errors, client_errors, slow, total_ms, max_ms)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (hour, area) DO UPDATE SET
    requests = core_requeststat.requests + EXCLUDED.requests,
    server_errors = core_requeststat.server_errors + EXCLUDED.server_errors,
    client_errors = core_requeststat.client_errors + EXCLUDED.client_errors,
    slow = core_requeststat.slow + EXCLUDED.slow,
    total_ms = core_requeststat.total_ms + EXCLUDED.total_ms,
    max_ms = GREATEST(core_requeststat.max_ms, EXCLUDED.max_ms)
"""


def area_of(path: str) -> str:
    """Tell which part of Ledgerax a path belongs to.

    Args:
        path: The request path.

    Returns:
        ``platform`` for the platform area, ``app`` for everything else.
    """
    return "platform" if path.startswith("/" + settings.PLATFORM_URL) else "app"


def count(path: str, status: int, ms: int, now: dt.datetime | None = None) -> None:
    """Add one answered request to the in-memory counters.

    Args:
        path: The request path.
        status: HTTP status of the response.
        ms: Response time in milliseconds.
        now: When it was answered (defaults to now).
    """
    hour = (now or timezone.now()).replace(minute=0, second=0, microsecond=0)
    with _lock:
        b = _buckets.setdefault((hour, area_of(path)), _Bucket())
        b.requests += 1
        b.server_errors += status >= 500
        b.client_errors += 400 <= status < 500
        b.slow += ms >= SLOW_MS
        b.total_ms += ms
        b.max_ms = max(b.max_ms, ms)


def flush(*, force: bool = False) -> int:
    """Write the in-memory counters to the database when it is time.

    Args:
        force: Write now, whatever the interval.

    Returns:
        Number of hour/area rows written.
    """
    global _last_flush, _last_prune
    interval = getattr(settings, "LEDGERAX_MONITOR_FLUSH_SECONDS", 30)
    now = time.monotonic()
    with _lock:
        if not _buckets or (not force and now - _last_flush < interval):
            return 0
        rows = list(_buckets.items())
        _buckets.clear()
        _last_flush = now
    try:
        with connection.cursor() as cur:
            for (hour, area), b in rows:
                cur.execute(
                    _UPSERT,
                    [
                        hour,
                        area,
                        b.requests,
                        b.server_errors,
                        b.client_errors,
                        b.slow,
                        b.total_ms,
                        b.max_ms,
                    ],
                )
            if now - _last_prune > 86400:
                _last_prune = now
                cutoff = timezone.now() - dt.timedelta(days=KEEP_DAYS)
                cur.execute("DELETE FROM core_requeststat WHERE hour < %s", [cutoff])
                cur.execute("DELETE FROM core_errorevent WHERE created_at < %s", [cutoff])
    except Exception:  # monitoring must never break a request
        logger.exception("Could not write request statistics")
        return 0
    return len(rows)


class RequestMonitorMiddleware:
    """Time every request and count errors for the platform overview."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Answer the request, then count it.

        Args:
            request: The incoming request.

        Returns:
            The response, unchanged.
        """
        if request.path_info.startswith(SKIP_PREFIXES):
            return self.get_response(request)
        start = time.perf_counter()
        response = self.get_response(request)
        count(request.path_info, response.status_code, int((time.perf_counter() - start) * 1000))
        flush()
        return response


def _location(exc: BaseException) -> str:
    """Find the innermost frame in Ledgerax's own code.

    Args:
        exc: The exception.

    Returns:
        ``path:line in function``, or the innermost frame of any code.
    """
    frames = traceback.extract_tb(exc.__traceback__)
    ours = [f for f in frames if "/ledgerax/" in f.filename and "site-packages" not in f.filename]
    if not (ours or frames):
        return ""
    frame = (ours or frames)[-1]
    name = frame.filename.split("/ledgerax/", 1)[-1]
    return f"{name}:{frame.lineno} in {frame.name}"[:300]


def record_error(sender: Any, request: HttpRequest | None = None, **kwargs: Any) -> None:
    """Store an unhandled request error; connected to ``got_request_exception``.

    Args:
        sender: The handler class (unused).
        request: The failing request.
        **kwargs: Signal arguments (unused).
    """
    import sys

    from ledgerax.core.models import ErrorEvent
    from ledgerax.tenancy import impersonation

    exc = sys.exc_info()[1]
    if exc is None or request is None:
        return
    user = getattr(request, "user", None)
    try:
        with impersonation.system_setup():
            ErrorEvent.objects.create(
                method=request.method or "",
                path=request.path[:300],
                exception=type(exc).__name__[:200],
                message=str(exc)[:500],
                location=_location(exc),
                user_id=user.pk if user is not None and user.is_authenticated else None,
                version=str(settings.LEDGERAX_VERSION)[:64],
            )
    except Exception:  # monitoring must never hide the real error
        logger.exception("Could not record a server error")


def connect_signals() -> None:
    """Record unhandled request errors."""
    got_request_exception.connect(record_error, dispatch_uid="monitoring-record-error")
