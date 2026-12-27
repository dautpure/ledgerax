"""What the Bank & reconciliation screens show: filters, totals, suggestions and accounts.

Read-only: nothing here links a bank line. The links themselves are made by
:mod:`ledgerax.bank.services` when the user confirms a match or presses a
Match button.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.db.models import Count, Max, Q, QuerySet, Sum
from django.http import QueryDict
from django.urls import reverse
from django.utils.dateparse import parse_date

from ledgerax.bank import services
from ledgerax.bank.csv_import import StatementError, parse_amount
from ledgerax.bank.models import BankAccount, BankImport, BankTransaction
from ledgerax.books.reports import balance_of
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company

#: Status tabs above the bank lines.
TABS = (("todo", "To match"), ("suggested", "Suggested"), ("matched", "Matched"), ("all", "All"))

_MATCHED = BankTransaction.Status.MATCHED


def _int(value: str | None) -> int | None:
    """Read an id from a query string.

    Args:
        value: The raw text.

    Returns:
        The number, or None if it isn't one.
    """
    return int(value) if value and value.isascii() and value.isdigit() else None


def _date(value: str | None) -> dt.date | None:
    """Read an ISO date from a query string.

    Args:
        value: The raw text.

    Returns:
        The date, or None if it isn't valid.
    """
    try:
        return parse_date(value or "")
    except ValueError:
        return None


@dataclass(frozen=True)
class LineFilter:
    """Filters chosen on the reconciliation screen.

    Attributes:
        status: One of :data:`TABS`.
        account: Bank account id, or None for all accounts.
        upload: Upload id, to show the lines of one file.
        direction: ``in``, ``out`` or empty for both.
        start: First date.
        end: Last date.
        q: Text or amount to look for.
        line: Bank line opened in the side panel.
    """

    status: str = "todo"
    account: int | None = None
    upload: int | None = None
    direction: str = ""
    start: dt.date | None = None
    end: dt.date | None = None
    q: str = ""
    line: int | None = None

    @classmethod
    def from_query(cls, query: QueryDict) -> LineFilter:
        """Read the filters from the URL, ignoring anything invalid.

        Args:
            query: ``request.GET``.

        Returns:
            The filters.
        """
        status, direction = query.get("status", "todo"), query.get("dir", "")
        return cls(
            status=status if status in dict(TABS) else "todo",
            account=_int(query.get("account")),
            upload=_int(query.get("upload")),
            direction=direction if direction in {"in", "out"} else "",
            start=_date(query.get("from")),
            end=_date(query.get("to")),
            q=query.get("q", "").strip(),
            line=_int(query.get("line")),
        )

    def narrow(self, lines: QuerySet[BankTransaction]) -> QuerySet[BankTransaction]:
        """Apply the direction, date and search filters.

        Args:
            lines: Bank lines.

        Returns:
            The lines that fit.
        """
        if self.direction:
            lines = (
                lines.filter(amount__gt=0) if self.direction == "in" else lines.filter(amount__lt=0)
            )
        if self.start:
            lines = lines.filter(date__gte=self.start)
        if self.end:
            lines = lines.filter(date__lte=self.end)
        if self.q:
            found = (
                Q(counterparty_name__icontains=self.q)
                | Q(description__icontains=self.q)
                | Q(reference__icontains=self.q)
            )
            try:
                amount = parse_amount(self.q)
            except StatementError:
                pass
            else:
                if amount.is_finite() and abs(amount) < Decimal(10) ** 16:
                    found |= Q(amount__in=[amount, -amount])
            lines = lines.filter(found)
        return lines


@dataclass(frozen=True)
class Overview:
    """Totals and suggestions for the chosen bank account (or all of them).

    Attributes:
        open_count: Lines not fully linked.
        open_amount: What is still to link on them.
        matched_count: Fully linked lines.
        matched_amount: Their total.
        proposals: Suggestion per open line, by line id.
    """

    open_count: int
    open_amount: Decimal
    matched_count: int
    matched_amount: Decimal
    proposals: dict[int, services.Proposal]

    @property
    def suggested(self) -> list[int]:
        """Ids of the open lines with a suggestion or a rule."""
        return [pk for pk, p in self.proposals.items() if p.found]

    @property
    def counts(self) -> dict[str, int]:
        """Number of lines per tab of :data:`TABS`."""
        return {
            "todo": self.open_count,
            "suggested": len(self.suggested),
            "matched": self.matched_count,
            "all": self.open_count + self.matched_count,
        }


def overview(company: Company, lines: QuerySet[BankTransaction]) -> Overview:
    """Count and add up bank lines, and look for suggestions for the open ones.

    Args:
        company: The company.
        lines: Its bank lines, possibly of one bank account or upload.

    Returns:
        The totals.
    """
    todo = list(lines.exclude(status=_MATCHED).prefetch_related("matches"))
    done = lines.filter(status=_MATCHED).aggregate(n=Count("id"), total=Sum("amount"))
    return Overview(
        open_count=len(todo),
        open_amount=sum((tx.remaining for tx in todo), ZERO),
        matched_count=done["n"],
        matched_amount=done["total"] or ZERO,
        proposals=services.proposals(company, todo) if todo else {},
    )


@dataclass(frozen=True)
class SuggestedDocument:
    """A suggestion with what the side panel shows about the document.

    Attributes:
        suggestion: The suggestion.
        noun: What it is, e.g. ``invoice``.
        url: The document's page.
        date: Its date.
        status: Its status in words.
    """

    suggestion: services.Suggestion
    noun: str
    url: str
    date: dt.date | None
    status: str


def describe(s: services.Suggestion) -> SuggestedDocument:
    """Look up the page, date and status of a suggested document.

    Args:
        s: The suggestion.

    Returns:
        The details.
    """
    doc: Any = s.obj
    if s.kind == "invoice":
        noun = "credit note" if doc.is_credit_note else "invoice"
        url = reverse("sales:detail", args=[doc.pk])
        return SuggestedDocument(s, noun, url, doc.issue_date, str(doc.display_status))
    if s.kind == "bill":
        url = reverse("purchases:bill_detail", args=[doc.pk])
        return SuggestedDocument(s, "bill", url, doc.bill_date, str(doc.display_status))
    if s.kind == "expense":
        url = reverse("purchases:expense_detail", args=[doc.pk])
        return SuggestedDocument(s, "expense", url, doc.date, "Booked")
    if s.kind == "receipt":
        url = reverse("receipts:review", args=[doc.pk])
        return SuggestedDocument(s, "receipt", url, doc.receipt_date, "Booked")
    url = reverse("books:vat_period", args=[doc.year, doc.quarter])
    return SuggestedDocument(s, "VAT return", url, doc.due_date, doc.get_status_display())


@dataclass
class AccountCard:
    """A bank account with its balance and uploads.

    Attributes:
        account: The bank account.
        ledger: Balance in the books.
        imported: Total of the imported lines.
        todo: Lines still to match.
        last_upload: When a statement was last uploaded.
    """

    account: BankAccount
    ledger: Decimal = ZERO
    imported: Decimal = ZERO
    todo: int = 0
    last_upload: dt.datetime | None = field(default=None)


def account_cards(company: Company) -> list[AccountCard]:
    """The company's bank accounts with balances, open lines and last upload.

    Args:
        company: The company.

    Returns:
        One card per account, active ones first.
    """
    lines = {
        row["bank_account"]: row
        for row in BankTransaction.objects.filter(company=company)
        .order_by()
        .values("bank_account")
        .annotate(total=Sum("amount"), todo=Count("id", filter=~Q(status=_MATCHED)))
    }
    uploads = dict(
        BankImport.objects.filter(company=company)
        .order_by()
        .values_list("bank_account")
        .annotate(last=Max("created_at"))
    )
    return [
        AccountCard(
            account=a,
            ledger=balance_of(a.ledger_account),
            imported=lines[a.pk]["total"] if a.pk in lines else ZERO,
            todo=lines[a.pk]["todo"] if a.pk in lines else 0,
            last_upload=uploads.get(a.pk),
        )
        for a in BankAccount.objects.filter(company=company)
        .select_related("ledger_account")
        .order_by("-is_active", "name", "id")
    ]


def upload_history(company: Company, limit: int = 20) -> QuerySet[BankImport]:
    """Recent uploads with how many of their lines are matched.

    Args:
        company: The company.
        limit: How many to return.

    Returns:
        Uploads, newest first, with ``lines`` and ``lines_matched``.
    """
    return (
        BankImport.objects.filter(company=company)
        .select_related("bank_account", "created_by")
        .annotate(
            lines=Count("transactions"),
            lines_matched=Count("transactions", filter=Q(transactions__status=_MATCHED)),
        )[:limit]
    )
