"""``manage.py seed_demo``: create demo accounts for development and staging."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ledgerax.demo.services import DemoToolsDisabledError, seed_demo
from ledgerax.users.models import User


class Command(BaseCommand):
    """Create demo accounts with Dutch sample companies, users and roles."""

    help = "Create demo accounts (flagged is_demo) with companies, users and memberships."

    def add_arguments(self, parser: CommandParser) -> None:
        """Define ``--accounts`` and ``--admin-email``.

        Args:
            parser: The argument parser.
        """
        parser.add_argument(
            "--accounts", type=int, default=3, help="How many demo accounts (1-50)."
        )
        parser.add_argument(
            "--admin-email", help="Existing user to add as admin of each demo account."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the generator and print a summary.

        Args:
            *args: Unused.
            **options: Parsed command-line options.

        Raises:
            CommandError: If demo tools are disabled or the admin user is unknown.
        """
        admin_user = None
        if options.get("admin_email"):
            admin_user = User.objects.filter(email=options["admin_email"].lower()).first()
            if admin_user is None:
                raise CommandError(f"No user with e-mail {options['admin_email']}")
        try:
            summary = seed_demo(options["accounts"], admin_user=admin_user)
        except (DemoToolsDisabledError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Created {summary}. Demo password: ledgerax-demo"))
