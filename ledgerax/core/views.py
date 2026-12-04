"""Health check used by the AWS load balancer and deploy pipeline."""

from __future__ import annotations

from django.conf import settings
from django.db import connection
from django.http import HttpRequest, JsonResponse


def healthz(request: HttpRequest) -> JsonResponse:
    """Report whether the app and its database are up.

    The deploy workflow compares ``version`` with the git SHA it deployed to
    confirm the new release is live.

    Args:
        request: The incoming request.

    Returns:
        JSON with ``status``, ``version``, ``env`` and ``database``; HTTP 503
        when the database cannot be reached.
    """
    db_ok = True
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
    except Exception:  # pragma: no cover - exercised only when the DB is down
        db_ok = False
    return JsonResponse(
        {
            "status": "ok" if db_ok else "degraded",
            "version": settings.LEDGERAX_VERSION,
            "env": settings.LEDGERAX_ENV,
            "database": "ok" if db_ok else "unreachable",
        },
        status=200 if db_ok else 503,
    )
