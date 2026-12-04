"""``manage.py purge_demo``: delete all demo data."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from ledgerax.demo.services import DemoToolsDisabledError, purge_demo


class Command(BaseCommand):
    """Delete every demo account and demo user (rows flagged ``is_demo``)."""

    help = "Delete all demo accounts and demo users. Real data is not touched."

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the purge and print what was deleted.

        Args:
            *args: Unused.
            **options: Unused.

        Raises:
            CommandError: If demo tools are disabled.
        """
        try:
            summary = purge_demo()
        except DemoToolsDisabledError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Deleted {summary}."))
