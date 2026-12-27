"""``manage.py run_daily_jobs``: everything that runs once a day."""

from __future__ import annotations

import logging
from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)

#: Commands in the order they run. Each must be safe to run twice on one day.
DAILY_JOBS = ("create_recurring_invoices", "send_compliance_reminders")


class Command(BaseCommand):
    """Run every daily job; one that fails doesn't stop the next."""

    help = "Run all daily jobs (scheduled at 06:00 UTC)."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the jobs in order.

        Args:
            *args: Unused.
            **options: Unused.

        Raises:
            CommandError: After all jobs ran, if any of them failed.
        """
        failed = []
        for name in DAILY_JOBS:
            try:
                call_command(name, stdout=self.stdout, stderr=self.stderr)
            except Exception:
                logger.exception("Daily job %s failed", name)
                failed.append(name)
        if failed:
            raise CommandError(f"Failed: {', '.join(failed)}")
