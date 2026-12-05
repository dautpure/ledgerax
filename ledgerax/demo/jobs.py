"""Run demo-data generate and delete outside the web request.

Generating demo data takes longer than a web request may run on staging
(gunicorn stops a request after 30 seconds and shows a bare "Internal Server
Error"), so the admin buttons start the work in a background thread and the
demo tools page shows how it went. Every run writes a ``demo.started`` audit
event, then ``demo.seed`` / ``demo.purge`` when it worked or ``demo.failed``
when it did not.

Only one job runs at a time in a web process. Tests and the management
commands run the work inline (``LEDGERAX_DEMO_IN_BACKGROUND = False``).
"""

from __future__ import annotations

import contextvars
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from ledgerax.core import audit
from ledgerax.core.rls import bypass_rls

logger = logging.getLogger(__name__)

#: Audit actions written by demo jobs, newest first on the tools page.
ACTIONS = ("demo.started", "demo.seed", "demo.purge", "demo.failed")

#: A job that started longer ago than this and never ended was cut off
#: (for example by a deploy) and no longer blocks the buttons.
STALE_AFTER = timedelta(minutes=15)

_lock = threading.Lock()


class JobRunningError(RuntimeError):
    """A demo job is already running in this process."""


@dataclass(frozen=True)
class LastJob:
    """The latest demo job, for the tools page.

    Attributes:
        action: ``demo.started`` while running, else how it ended.
        summary: What it did, or the error.
        at: When the event was written.
    """

    action: str
    summary: str
    at: datetime

    @property
    def running(self) -> bool:
        """True while the job has started and not yet ended.

        Returns:
            Whether the job is still running.
        """
        return self.action == "demo.started" and timezone.now() - self.at < STALE_AFTER

    @property
    def failed(self) -> bool:
        """True if the job stopped with an error or was cut off.

        Returns:
            Whether the job failed.
        """
        return self.action == "demo.failed" or (self.action == "demo.started" and not self.running)


def last_job() -> LastJob | None:
    """Return the latest demo job event, or None if there was none.

    Returns:
        The latest event.
    """
    from ledgerax.core.models import AuditEvent

    with bypass_rls():
        event = AuditEvent.objects.filter(action__in=ACTIONS).order_by("-created_at", "-pk").first()
    if event is None:
        return None
    return LastJob(event.action, event.summary, event.created_at)


def _run(label: str, work: Callable[[], object]) -> None:
    """Do the work, recording the outcome; always release the lock and connection.

    Args:
        label: What runs, for the audit log ("Generate 3 accounts").
        work: The job; it writes its own success event.
    """
    try:
        work()
    except Exception as exc:
        logger.exception("Demo job failed: %s", label)
        audit.record("demo.failed", summary=f"{label} failed: {exc}"[:300])
    finally:
        _lock.release()
        if settings.LEDGERAX_DEMO_IN_BACKGROUND:
            connection.close()


def start(label: str, work: Callable[[], object]) -> None:
    """Start a demo job, in a background thread unless configured inline.

    Args:
        label: What runs, shown on the tools page while it runs.
        work: The job, e.g. ``lambda: seed_demo(3)``.

    Raises:
        JobRunningError: Another demo job is still running in this process.
    """
    if not _lock.acquire(blocking=False):
        raise JobRunningError("Demo data is still being changed; wait until it has finished.")
    try:
        audit.record("demo.started", summary=label)
    except BaseException:
        _lock.release()
        raise
    if not settings.LEDGERAX_DEMO_IN_BACKGROUND:
        _run(label, work)
        return
    # Copy the request's context so the audit events name the platform admin.
    ctx = contextvars.copy_context()
    thread = threading.Thread(
        target=ctx.run, args=(_run, label, work), name="ledgerax-demo", daemon=True
    )
    thread.start()
