"""Demo data for payment reminders: what was sent for invoices that are long overdue."""

from __future__ import annotations

from ledgerax.sales.models import InvoiceReminder
from ledgerax.sales.reminders import FINAL_FROM, draft, overdue_invoices, record
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User


def seed_reminders(company: Company, owner: User) -> int:
    """Record a friendly reminder for every second invoice overdue by a month or more.

    Args:
        company: A demo company with invoices.
        owner: The demo owner who sent them.

    Returns:
        The number of reminders.
    """
    late = [i for i in overdue_invoices(company) if draft(i).days_overdue >= FINAL_FROM]
    for invoice in late[::2]:
        record(draft(invoice, InvoiceReminder.Level.FIRST), InvoiceReminder.Status.SENT, owner)
    return len(late[::2])
