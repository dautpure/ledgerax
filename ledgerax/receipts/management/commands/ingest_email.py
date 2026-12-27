"""Put a saved e-mail (.eml) through the receipt inbox, to test without a mail server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from ledgerax.receipts import inbound
from ledgerax.receipts.email_views import test_enabled


class Command(BaseCommand):
    """``manage.py ingest_email mail.eml --to receipts+acme-1k7q2mz@in.ledgerax.test``."""

    help = "File a saved .eml in a company's receipt inbox (development and staging only)."

    def add_arguments(self, parser: CommandParser) -> None:
        """Add the file and recipient arguments.

        Args:
            parser: The argument parser.
        """
        parser.add_argument("file", type=Path)
        parser.add_argument("--to", required=True, help="The company's receipt address.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Read the file and file the mail.

        Args:
            *args: Unused.
            **options: ``file`` and ``to``.

        Raises:
            CommandError: In production, or when nothing was filed.
        """
        if not test_enabled():
            raise CommandError("Only for development and staging.")
        records = inbound.ingest(options["file"].read_bytes(), [options["to"]], is_test=True)
        if not records:
            raise CommandError("Nothing filed: unknown address, or this mail came in before.")
        inbound.read_now(records)
        for r in records:
            self.stdout.write(f"{r}: {r.files_added} receipt(s), {len(r.skipped)} skipped.")
