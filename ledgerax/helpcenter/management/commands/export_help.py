"""Export the help center and academy as JSON lines for the AI assistant."""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from ledgerax.helpcenter.content import corpus


class Command(BaseCommand):
    """Write one JSON object per help page, course and lesson."""

    help = "Export help pages, courses and lessons as JSON lines (for search/AI indexing)."

    def add_arguments(self, parser: CommandParser) -> None:
        """Add ``--output``.

        Args:
            parser: The argument parser.
        """
        parser.add_argument("--output", help="File to write; standard output when left out.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Write the export.

        Args:
            *args: Unused.
            **options: Parsed options.
        """
        lines = [json.dumps(row, ensure_ascii=False) for row in corpus()]
        if options.get("output"):
            with open(options["output"], "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            self.stdout.write(f"Wrote {len(lines)} documents to {options['output']}.")
        else:
            self.stdout.write("\n".join(lines))
