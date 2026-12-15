"""Make the monthly plan invoices, e.g. from a scheduled task on the 1st."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from ledgerax.billing import services


class Command(BaseCommand):
    """``manage.py create_subscription_invoices [--month YYYY-MM]``."""

    help = "Invoice every paying customer account for its plan for one month."

    def add_arguments(self, parser: CommandParser) -> None:
        """Accept the month to bill.

        Args:
            parser: The argument parser.
        """
        parser.add_argument("--month", help="YYYY-MM; defaults to the current month.")

    def handle(self, *args: Any, **options: Any) -> None:
        """Make the invoices and report how many.

        Args:
            *args: Unused.
            **options: ``month``.
        """
        month = options.get("month")
        period = dt.date.fromisoformat(f"{month}-01") if month else timezone.localdate()
        made = services.invoice_month(period)
        self.stdout.write(f"{len(made)} invoice(s) made for {period:%Y-%m}.")
