"""Read receipts that are stuck in "Reading" (cut off by a deploy or a crash)."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from ledgerax.core.rls import bypass_rls, tenant_context
from ledgerax.receipts import services


class Command(BaseCommand):
    """``manage.py read_receipts``: read stuck receipts again, inline."""

    help = "Read receipts that have been in 'Reading' for more than 10 minutes."

    def handle(self, *args: Any, **options: Any) -> None:
        """Find stuck receipts and read each in its own account's context.

        Args:
            *args: Unused.
            **options: Unused.
        """
        with bypass_rls():
            todo = [(r.pk, r.account_id) for r in services.stuck()]
        for pk, account_id in todo:
            with tenant_context(account_id):
                receipt = services.Receipt.objects.get(pk=pk)
                services.read_receipt(receipt)
        self.stdout.write(f"Read {len(todo)} receipt(s).")
