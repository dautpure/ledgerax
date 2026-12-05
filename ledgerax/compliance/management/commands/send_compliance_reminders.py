"""``manage.py send_compliance_reminders``: the daily reminder job."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from ledgerax.compliance.reminders import send_reminders


class Command(BaseCommand):
    """Refresh every compliance calendar and e-mail the reminders due today."""

    help = "Refresh compliance calendars and e-mail due reminders (run daily)."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the job and report how many e-mails went out.

        Args:
            *args: Unused.
            **options: Unused.
        """
        sent = send_reminders()
        self.stdout.write(f"Sent {sent} reminder e-mail(s).")
