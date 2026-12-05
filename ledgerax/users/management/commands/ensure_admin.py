"""``manage.py ensure_admin``: create or reset a platform admin without prompts.

Meant for one-off ECS tasks, where interactive commands cannot run. The
password is read from the ``ADMIN_PASSWORD`` environment variable (or a file
given with ``--password-file``) so it never appears in the command line.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ledgerax.users.models import User


class Command(BaseCommand):
    """Create the user as superuser, or reset an existing user's password and make them staff."""

    help = "Create or reset a platform admin. Password from ADMIN_PASSWORD."

    def add_arguments(self, parser: CommandParser) -> None:
        """Define ``--email`` and ``--password-file``.

        Args:
            parser: The argument parser.
        """
        parser.add_argument("--email", required=True)
        parser.add_argument("--password-file", help="Read the password from this file instead.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Create or update the admin and report which happened.

        Args:
            *args: Unused.
            **options: Parsed options.

        Raises:
            CommandError: If no password is supplied or it is shorter than 12 characters.
        """
        if options.get("password_file"):
            password = Path(options["password_file"]).read_text().strip()
        else:
            password = os.environ.get("ADMIN_PASSWORD", "")
        if len(password) < 12:
            raise CommandError("Set ADMIN_PASSWORD (at least 12 characters).")
        email = options["email"].strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        if user is None:
            User.objects.create_superuser(email, password)
            self.stdout.write(self.style.SUCCESS(f"Created admin {email}."))
            return
        user.set_password(password)
        user.is_staff = user.is_superuser = user.is_active = True
        user.save(update_fields=["password", "is_staff", "is_superuser", "is_active"])
        self.stdout.write(self.style.SUCCESS(f"Reset password for admin {email}."))
