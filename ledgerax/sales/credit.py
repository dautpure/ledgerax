"""A credit check from a company's own books: what a customer owes and how they pay.

Everything comes from invoices already in Ledgerax, so a check costs nothing
and no customer data leaves the app. It says how a customer has behaved
towards *this* company; it can't see debts to others. The result only warns:
the user decides whether to invoice.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from ledgerax.bank.services import invoice_open_amount
from ledgerax.core.money import ZERO
from ledgerax.crm.models import Contact
from ledgerax.sales.models import Invoice
from ledgerax.web.templatetags.ui import eur

#: Paid invoices older than this many days no longer count towards payment behaviour.
HISTORY_DAYS = 730
#: More than this many days late makes a customer a late payer.
LATE_DAYS = 7
#: More than this many days late makes a customer a risk.
RISK_DAYS = 30

NEW, GOOD, LATE, RISK = "new", "good", "late", "risk"

#: Rating -> (label, badge class).
RATINGS = {
    NEW: ("No history yet", "badge-draft"),
    GOOD: ("Pays on time", "badge-paid"),
    LATE: ("Pays late", "badge-warning"),
    RISK: ("Payment risk", "badge-overdue"),
}


@dataclass(frozen=True)
class CreditCheck:
    """What the books say about one customer.

    Attributes:
        open_amount: What they owe now, including VAT, less open credit notes.
        overdue_amount: The part past its due date.
        days_overdue: How long the oldest unpaid invoice is overdue; 0 for none.
        paid_count: Invoices they paid in the last two years.
        average_days: Average days from invoice date to payment, if any were paid.
        average_late: Average days past the due date, counting early as zero.
        late_count: How many of the paid invoices came after the due date.
        limit: Their credit limit, if one is set.
    """

    open_amount: Decimal = ZERO
    overdue_amount: Decimal = ZERO
    days_overdue: int = 0
    paid_count: int = 0
    average_days: int | None = None
    average_late: int = 0
    late_count: int = 0
    limit: Decimal | None = None

    @property
    def rating(self) -> str:
        """The rating: ``new``, ``good``, ``late`` or ``risk``."""
        worst = max(self.days_overdue, self.average_late)
        if worst > RISK_DAYS:
            return RISK
        if worst > LATE_DAYS:
            return LATE
        return GOOD if self.paid_count else NEW

    @property
    def label(self) -> str:
        """The rating in words."""
        return RATINGS[self.rating][0]

    @property
    def badge(self) -> str:
        """Badge class for the rating."""
        return RATINGS[self.rating][1]

    @property
    def is_over_limit(self) -> bool:
        """True when they already owe more than their credit limit."""
        return self.limit is not None and self.open_amount > self.limit

    @property
    def room(self) -> Decimal | None:
        """What can still be invoiced within the limit (never negative); None without a limit."""
        return None if self.limit is None else max(self.limit - self.open_amount, ZERO)

    def warnings(self, extra: Decimal = ZERO) -> list[str]:
        """Reasons to think twice before invoicing more.

        Args:
            extra: Total of a new invoice, including VAT.

        Returns:
            Full sentences; empty when there is nothing to warn about.
        """
        out = []
        after = self.open_amount + extra
        if self.limit is not None and after > self.limit:
            out.append(
                f"{'With this invoice they' if extra else 'They'} owe {eur(after)}, "
                f"above their credit limit of {eur(self.limit)}."
            )
        if self.days_overdue > LATE_DAYS:
            out.append(
                f"{eur(self.overdue_amount)} is overdue, the oldest invoice by "
                f"{self.days_overdue} days."
            )
        if self.average_late > LATE_DAYS:
            out.append(f"They pay {self.average_late} days after the due date on average.")
        return out


@dataclass(frozen=True)
class DraftCheck:
    """The credit check shown on a draft invoice.

    Attributes:
        check: The customer's check, without the draft.
        warnings: Its warnings, counting the draft.
    """

    check: CreditCheck
    warnings: list[str]


def check_draft(invoice: Invoice) -> DraftCheck | None:
    """Check the customer of a draft invoice, counting the draft itself.

    Args:
        invoice: An invoice or credit note.

    Returns:
        The check; None for final documents and credit notes.
    """
    if not invoice.is_draft or invoice.is_credit_note:
        return None
    check = credit_check(invoice.contact)
    return DraftCheck(check, check.warnings(invoice.total))


def credit_checks(
    contacts: Iterable[Contact], today: dt.date | None = None
) -> dict[int, CreditCheck]:
    """Check several customers at once, with a fixed number of queries.

    Args:
        contacts: Customers of one company.
        today: Reference date; defaults to today.

    Returns:
        Contact id to check, for every contact given.
    """
    today = today or dt.date.today()
    by_id = {c.pk: c for c in contacts}
    open_docs: dict[int, list[Invoice]] = {pk: [] for pk in by_id}
    paid: dict[int, list[Invoice]] = {pk: [] for pk in by_id}
    docs = Invoice.objects.filter(contact__in=by_id)
    for inv in docs.filter(status=Invoice.Status.OPEN).prefetch_related("bank_matches"):
        open_docs[inv.contact_id].append(inv)
    for inv in docs.filter(
        status=Invoice.Status.PAID,
        kind=Invoice.Kind.INVOICE,
        paid_on__gte=today - dt.timedelta(days=HISTORY_DAYS),
    ):
        paid[inv.contact_id].append(inv)
    return {pk: _check(contact, open_docs[pk], paid[pk], today) for pk, contact in by_id.items()}


def credit_check(contact: Contact, today: dt.date | None = None) -> CreditCheck:
    """Check one customer.

    Args:
        contact: The customer.
        today: Reference date; defaults to today.

    Returns:
        The check.
    """
    return credit_checks([contact], today)[contact.pk]


def _check(
    contact: Contact, open_docs: list[Invoice], paid: list[Invoice], today: dt.date
) -> CreditCheck:
    """Work out one customer's figures from their documents.

    Args:
        contact: The customer.
        open_docs: Their open invoices and credit notes, with bank links loaded.
        paid: Their invoices paid within the history window.
        today: Reference date.

    Returns:
        The check.
    """
    open_amount = overdue = ZERO
    days_overdue = 0
    for inv in open_docs:
        amount = invoice_open_amount(inv)
        open_amount += amount
        if not inv.is_credit_note and inv.due_date and inv.due_date < today:
            overdue += amount
            days_overdue = max(days_overdue, (today - inv.due_date).days)
    took = [(i.paid_on - i.issue_date).days for i in paid if i.paid_on]
    late = [max((i.paid_on - i.due_date).days, 0) for i in paid if i.paid_on and i.due_date]
    return CreditCheck(
        open_amount=open_amount,
        overdue_amount=overdue,
        days_overdue=days_overdue,
        paid_count=len(paid),
        average_days=round(sum(took) / len(took)) if took else None,
        average_late=round(sum(late) / len(late)) if late else 0,
        late_count=sum(1 for days in late if days),
        limit=contact.credit_limit,
    )
