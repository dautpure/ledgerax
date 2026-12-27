"""What the Bank & reconciliation screens show: filters, totals, suggestions and accounts.

Read-only: nothing here links a bank line. The links themselves are made by
:mod:`ledgerax.bank.services` when the user confirms a match or presses a
Match button.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, Max, Q, QuerySet, Sum
from django.http import QueryDict
from django.urls import reverse
from django.utils.dateparse import parse_date

from ledgerax.attachments.models import Attachment
from ledgerax.bank import services
from ledgerax.bank.csv_import import StatementError, parse_amount
from ledgerax.bank.models import BankAccount, BankImport, BankTransaction
from ledgerax.books.models import LedgerAccount
from ledgerax.books.reports import balance_of
from ledgerax.core.money import ZERO
from ledgerax.purchases.models import Expense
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


def typed_amount(text: str) -> Decimal | None:
    """Read a search text as an amount.

    Args:
        text: What the user typed, e.g. ``1.149,50``.

    Returns:
        The amount, or None if it isn't one.
    """
    try:
        amount = parse_amount(text)
    except StatementError:
        return None
    return amount if amount.is_finite() and abs(amount) < Decimal(10) ** 16 else None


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
            amount = typed_amount(self.q)
            if amount is not None:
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
    todo = list(
        lines.exclude(status=_MATCHED)
        .select_related("bank_account", "company")
        .prefetch_related("matches")
    )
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
    if s.kind == "transfer":
        url = reverse("bank:transaction", args=[doc.pk])
        return SuggestedDocument(s, "other line", url, doc.date, doc.description or "Bank line")
    if s.kind == "own_account":
        note = "Its statement isn't uploaded yet, or that line is older"
        return SuggestedDocument(s, "accounts", reverse("bank:accounts"), None, note)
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


@dataclass(frozen=True)
class BalanceCheck:
    """Whether the imported lines explain the balance the bank reports.

    Attributes:
        balance: Closing balance according to the bank.
        date: Its date.
        gap: Amount of the lines missing since the previous balance (negative
            when lines are there twice); None for the first balance, which is
            the starting point.
    """

    balance: Decimal
    date: dt.date
    gap: Decimal | None


def balance_checks(company: Company) -> dict[int, BalanceCheck]:
    """Compare every closing balance with the one before it, per bank account.

    The balance may only change by the lines in between. A later line of the
    closing day itself, brought in by a newer upload, is not counted: the bank
    couldn't know it yet.

    Args:
        company: The company.

    Returns:
        ``{upload id: check}`` for the uploads with a closing balance.
    """
    known: dict[int, list[BankImport]] = {}
    for upload in BankImport.objects.filter(
        company=company, closing_balance__isnull=False, closing_date__isnull=False
    ).order_by("closing_date", "id"):
        known.setdefault(upload.bank_account_id, []).append(upload)
    moves: dict[int, list[tuple[dt.date, int, Decimal]]] = {}
    for account, date, source, total in (
        BankTransaction.objects.filter(company=company, bank_account__in=known)
        .order_by()
        .values_list("bank_account", "date", "bank_import")
        .annotate(total=Sum("amount"))
    ):
        moves.setdefault(account, []).append((date, source or 0, total))
    out = {}
    for account, uploads in known.items():
        previous: tuple[Decimal, Decimal] | None = None
        for upload in uploads:
            closing, day = upload.closing_balance, upload.closing_date
            assert closing is not None and day is not None  # noqa: S101 - filtered above
            moved = sum(
                (
                    total
                    for date, source, total in moves.get(account, [])
                    if date < day or (date == day and source <= upload.pk)
                ),
                ZERO,
            )
            gap = None if previous is None else (closing - previous[0]) - (moved - previous[1])
            out[upload.pk] = BalanceCheck(closing, day, gap)
            previous = (closing, moved)
    return out


def known_balance(account: BankAccount) -> tuple[Decimal, dt.date | None]:
    """What the uploaded statements say is on a bank account now.

    Args:
        account: The bank account.

    Returns:
        The latest closing balance plus every line after it, and the date of
        that closing balance; just the sum of the lines and None when no
        closing balance is known.
    """
    total = BankTransaction.objects.filter(bank_account=account).aggregate(t=Sum("amount"))["t"]
    latest = (
        BankImport.objects.filter(
            bank_account=account, closing_balance__isnull=False, closing_date__isnull=False
        )
        .order_by("-closing_date", "-id")
        .first()
    )
    if latest is None or latest.closing_balance is None:
        return total or ZERO, None
    newer = BankTransaction.objects.filter(bank_account=account).filter(
        Q(date__gt=latest.closing_date) | Q(date=latest.closing_date, bank_import__gt=latest.pk)
    )
    balance = latest.closing_balance + (newer.aggregate(t=Sum("amount"))["t"] or ZERO)
    return balance, latest.closing_date


@dataclass(frozen=True)
class BooksCheck:
    """The bank's latest balance next to the books on the same day.

    Attributes:
        bank: Balance according to the bank.
        date: Its date.
        books: Balance of the ledger account on that date.
        to_match: Lines up to that date that are not linked yet.
        expenses: Expenses paid from this account that are in the books
            already but not linked to a bank line. Linking one books nothing,
            so their lines are in ``to_match`` and in ``books``.
        missing: Amount of statement lines missing since the balance before.
    """

    bank: Decimal
    date: dt.date
    books: Decimal
    to_match: Decimal
    expenses: Decimal
    missing: Decimal

    @property
    def unexplained(self) -> Decimal:
        """Difference left once every line and expense is matched; zero when all agrees."""
        return self.bank - self.books - self.to_match - self.expenses


def books_check(account: BankAccount, checks: dict[int, BalanceCheck]) -> BooksCheck | None:
    """Compare the books with the latest closing balance of a bank account.

    Args:
        account: The bank account.
        checks: From :func:`balance_checks`.

    Returns:
        The comparison, or None while no closing balance is known.
    """
    latest = (
        BankImport.objects.filter(bank_account=account, pk__in=checks)
        .order_by("-closing_date", "-id")
        .first()
    )
    if latest is None:
        return None
    check = checks[latest.pk]
    todo = (
        BankTransaction.objects.filter(bank_account=account, date__lte=check.date)
        .exclude(status=_MATCHED)
        .prefetch_related("matches")
    )
    expenses = ZERO
    if account.ledger_account.system_key == "bank":  # the account expenses are booked to
        found = Expense.objects.filter(
            company=account.company_id,
            paid_from=Expense.PaidFrom.BANK,
            reversal_entry__isnull=True,
            journal_entry__isnull=False,
            bank_matches__isnull=True,
            date__lte=check.date,
        ).aggregate(total=Sum("gross_amount"))
        expenses = found["total"] or ZERO
    return BooksCheck(
        bank=check.balance,
        date=check.date,
        books=balance_of(account.ledger_account, check.date),
        to_match=sum((tx.remaining for tx in todo), ZERO),
        expenses=expenses,
        missing=check.gap or ZERO,
    )


def in_transit(company: Company) -> tuple[LedgerAccount, Decimal] | None:
    """Transfers between own accounts of which only one side is booked.

    Args:
        company: The company.

    Returns:
        The *Money in transit* account and the amount on it, or None when it is zero.
    """
    account = LedgerAccount.objects.filter(company=company, system_key="transit").first()
    if account is None:
        return None
    amount = balance_of(account)
    return (account, abs(amount)) if amount else None


def upload_files(uploads: Iterable[BankImport]) -> dict[int, int]:
    """Attachment id of the original file per upload.

    Args:
        uploads: Uploads on the page.

    Returns:
        ``{upload id: attachment id}``; older uploads have no file.
    """
    return dict(
        Attachment.objects.filter(
            content_type=ContentType.objects.get_for_model(BankImport),
            object_id__in=[u.pk for u in uploads],
            removed_at__isnull=True,
        ).values_list("object_id", "pk")
    )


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
