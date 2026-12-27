"""``manage.py create_recurring_invoices``: make the invoices that are due today."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from ledgerax.recurring.services import run_all


class Command(BaseCommand):
    """Make every due recurring invoice; running it twice makes nothing extra."""

    help = "Make the recurring invoices that are due (run daily)."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the job and report the counts.

        Args:
            *args: Unused.
            **options: Unused.

        Raises:
            CommandError: If a schedule raised an unexpected error.
        """
        result = run_all()
        self.stdout.write(f"Made {result.invoices} invoice(s), sent {result.mails} e-mail(s).")
        if result.failed:
            raise CommandError(f"Schedules that failed: {result.failed}")
