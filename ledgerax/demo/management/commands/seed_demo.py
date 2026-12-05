"""``manage.py seed_demo``: create demo accounts for development and staging."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ledgerax.demo.services import DEMO_PASSWORD, DemoToolsDisabledError, seed_demo


class Command(BaseCommand):
    """Create demo accounts with Dutch sample companies, users and roles.

    Each account gets its own ``admin@<name>.com`` customer admin.
    """

    help = "Create demo accounts (flagged is_demo) with companies, users and memberships."

    def add_arguments(self, parser: CommandParser) -> None:
        """Define ``--accounts``.

        Args:
            parser: The argument parser.
        """
        parser.add_argument(
            "--accounts", type=int, default=3, help="How many demo accounts (1-50)."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the generator and print a summary.

        Args:
            *args: Unused.
            **options: Parsed command-line options.

        Raises:
            CommandError: If demo tools are disabled or the count is out of range.
        """
        try:
            summary = seed_demo(options["accounts"])
        except (DemoToolsDisabledError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Created {summary}. Demo password: {DEMO_PASSWORD}"))
