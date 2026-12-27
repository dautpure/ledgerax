"""The readiness score: is a financial year complete enough to close?

:func:`check_year` looks at up to five things and returns a
:class:`ReadinessCheck` with one :class:`Item` each, a score and a link to fix
what is open. The Year-end screen and Move to a BV both show it, and the
accountant pack prints it.

1. every bank line is linked;
2. every bill and expense has its receipt or invoice attached;
3. no VAT correction (suppletie) is waiting;
4. private use is booked, or marked as not applicable;
5. the hours for the hours criterion are checked and the proof is kept.

The last two exist only for an eenmanszaak or VOF, so a BV is scored out of
three. The score never blocks closing: a person may close with open points
after confirming them. The hard rules (VAT returns final, years in order) stay
in :func:`ledgerax.books.year_end.close_blockers`.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Q
from django.urls import reverse

from ledgerax.attachments.services import attachment_counts
from ledgerax.bank.models import BankTransaction
from ledgerax.books import vat_correction
from ledgerax.books.models import FiscalYear, JournalEntry
from ledgerax.books.year_end import is_owner_business, year_bounds, year_of
from ledgerax.core import audit
from ledgerax.owner.hours import HoursProgress, progress
from ledgerax.owner.models import IncomeTaxYear, PrivateUse
from ledgerax.purchases.models import Bill, Expense
from ledgerax.readiness.models import ReadinessMark
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

MarkItem = ReadinessMark.Item
State = ReadinessMark.State


@dataclass(frozen=True)
class Item:
    """One point of the score.

    Attributes:
        code: Stable key, e.g. ``bank``.
        title: What must be in order.
        ready: Whether it is.
        detail: What was found, in one sentence.
        url: Screen to fix it on.
        action: Text of the link to that screen.
        count: Number of open records, where they can be counted.
        mark: The person's mark that counts for this point, if any.
        can_mark: States a person may choose here.
    """

    code: str
    title: str
    ready: bool
    detail: str
    url: str
    action: str
    count: int = 0
    mark: ReadinessMark | None = None
    can_mark: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ReadinessCheck:
    """The score of one financial year.

    Attributes:
        fy: The year.
        items: The points, in order.
    """

    fy: FiscalYear
    items: tuple[Item, ...]

    @property
    def total(self) -> int:
        """Number of points that apply to this company."""
        return len(self.items)

    @property
    def ready(self) -> int:
        """Number of points in order."""
        return sum(i.ready for i in self.items)

    @property
    def percent(self) -> int:
        """Share of the points in order, 0 to 100."""
        return round(100 * self.ready / self.total)

    @property
    def is_complete(self) -> bool:
        """True when every point is in order."""
        return self.ready == self.total

    @property
    def warnings(self) -> list[Item]:
        """The points that are still open."""
        return [i for i in self.items if not i.ready]

    @property
    def fingerprint(self) -> str:
        """Changes when the open points change, so nobody confirms an outdated list."""
        text = "|".join(f"{i.code}:{i.detail}" for i in self.warnings)
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def _plural(n: int, one: str, many: str) -> str:
    """A count with the right word.

    Args:
        n: The count.
        one: Word for one.
        many: Word for zero or more than one.

    Returns:
        E.g. ``3 bank lines``.
    """
    return f"{n} {one if n == 1 else many}"


# --- The points --------------------------------------------------------------


def unlinked_bank_lines(fy: FiscalYear) -> int:
    """Count the bank lines of a year that are not fully linked.

    Args:
        fy: The year.

    Returns:
        The number, partly linked lines included.
    """
    return (
        BankTransaction.objects.filter(company=fy.company, date__gte=fy.start, date__lte=fy.end)
        .exclude(status=BankTransaction.Status.MATCHED)
        .count()
    )


def _bank(fy: FiscalYear) -> Item:
    """Whether every bank line of the year is linked.

    Args:
        fy: The year.

    Returns:
        The point. A year with postings but without any bank line is open:
        its statements were never uploaded.
    """
    in_year = Q(company=fy.company, date__gte=fy.start, date__lte=fy.end)
    n = unlinked_bank_lines(fy)
    url = f"{reverse('bank:transactions')}?status=todo&from={fy.start}&to={fy.end}"
    if n:
        detail = f"{_plural(n, 'bank line is', 'bank lines are')} not linked yet."
    elif not BankTransaction.objects.filter(in_year).exists():
        if JournalEntry.objects.filter(in_year).exists():
            return Item(
                "bank",
                "Bank lines linked",
                False,
                "No bank statement was uploaded for this year.",
                reverse("bank:upload"),
                "Upload a statement",
            )
        detail = "No bookings in this year."
    else:
        detail = "Every bank line is linked."
    return Item(
        "bank", "Bank lines linked", not n, detail, url, "Open bank & reconciliation", count=n
    )


def missing_proof(fy: FiscalYear) -> tuple[list[Bill], list[Expense]]:
    """Bills and expenses of a year without any file attached.

    Draft bills and voided expenses don't count: they are not in the books.

    Args:
        fy: The year.

    Returns:
        ``(bills, expenses)``, oldest first.
    """
    bills = list(
        Bill.objects.filter(company=fy.company, bill_date__gte=fy.start, bill_date__lte=fy.end)
        .exclude(status=Bill.Status.DRAFT)
        .select_related("contact")
        .order_by("bill_date", "id")
    )
    expenses = list(
        Expense.objects.filter(
            company=fy.company,
            date__gte=fy.start,
            date__lte=fy.end,
            reversal_entry__isnull=True,
        ).order_by("date", "id")
    )
    has_bill, has_expense = attachment_counts(bills), attachment_counts(expenses)
    return (
        [b for b in bills if not has_bill.get(b.pk)],
        [e for e in expenses if not has_expense.get(e.pk)],
    )


def _proof(fy: FiscalYear) -> Item:
    """Whether every bill and expense has its proof.

    Args:
        fy: The year.

    Returns:
        The point.
    """
    bills, expenses = missing_proof(fy)
    n = len(bills) + len(expenses)
    parts = []
    if bills:
        parts.append(_plural(len(bills), "bill", "bills"))
    if expenses:
        parts.append(_plural(len(expenses), "expense", "expenses"))
    return Item(
        "proof",
        "Receipts and invoices attached",
        not n,
        f"{' and '.join(parts)} without a receipt or invoice."
        if n
        else "Every bill and expense has its proof.",
        reverse("readiness:missing_proof", args=[fy.year]),
        "See which ones",
        count=n,
    )


def open_corrections(fy: FiscalYear) -> list[vat_correction.Case]:
    """VAT corrections of quarters in a year that still need a decision or filing.

    Args:
        fy: The year.

    Returns:
        The cases, oldest quarter first.
    """
    return [
        c
        for c in vat_correction.open_cases(fy.company)
        if c.needs_action and fy.start <= c.period.end and c.period.start <= fy.end
    ]


def _corrections(fy: FiscalYear) -> Item:
    """Whether a suppletie for this year is still waiting.

    Args:
        fy: The year.

    Returns:
        The point.
    """
    cases = open_corrections(fy)
    names = ", ".join(str(c.period) for c in cases)
    return Item(
        "vat",
        "No open VAT corrections",
        not cases,
        f"Suppletie still to do for {names}." if cases else "No suppletie is waiting.",
        reverse("books:vat_corrections"),
        "Open VAT corrections",
        count=len(cases),
    )


def _private_use(fy: FiscalYear, marks: dict[str, ReadinessMark]) -> Item:
    """Whether private use of the car and phone is dealt with.

    Args:
        fy: The year.
        marks: The year's marks by item.

    Returns:
        The point.
    """
    booked = PrivateUse.objects.filter(
        company=fy.company, year=fy.year, entry__isnull=False
    ).exists()
    mark = None if booked else marks.get(MarkItem.PRIVATE_USE)
    if booked:
        detail = "Private use is booked, with VAT in box 1d where it applies."
    elif mark:
        detail = "Marked as not applicable."
    else:
        detail = "Private use of a business car, phone or internet is not booked."
    return Item(
        "private_use",
        "Private use corrected",
        booked or mark is not None,
        detail,
        reverse("owner:private_use", args=[fy.year]),
        "Open private use",
        mark=mark,
        can_mark=() if booked else ((State.NOT_APPLICABLE, "No private use"),),
    )


def hours_of(fy: FiscalYear) -> HoursProgress:
    """The entrepreneur's hours in a year.

    Args:
        fy: The year.

    Returns:
        The progress. Without a chosen entrepreneur, all hours of the company.
    """
    inputs = IncomeTaxYear.objects.filter(company=fy.company, year=fy.year).first()
    if inputs is None:
        return progress(fy.company, None, fy.year)
    return progress(
        fy.company,
        inputs.owner_id,
        fy.year,
        job_hours=inputs.job_hours,
        starter=inputs.starter,
    )


def _hours(fy: FiscalYear, marks: dict[str, ReadinessMark]) -> Item:
    """Whether the hours are checked and the proof is kept.

    Args:
        fy: The year.
        marks: The year's marks by item.

    Returns:
        The point. A mark stops counting once the hours change.
    """
    p = hours_of(fy)
    mark = marks.get(MarkItem.HOURS)
    changed = mark is not None and mark.state == State.PROOF_KEPT and mark.hours != p.total
    logged = f"{p.total:,.0f} of {p.target:,.0f} hours"
    if mark is not None and mark.state == State.NOT_APPLICABLE:
        detail = f"{logged}. Marked: you don't claim the self-employed deduction."
    elif changed:
        detail = f"{logged}. The hours changed after you checked them: save the overview again."
    elif mark is not None:
        detail = f"{logged}. Checked, and the overview is kept as proof."
    elif p.met:
        detail = f"{logged}: enough. Save the overview as proof and tick this off."
    elif p.total >= p.target:
        detail = f"{logged}, but not more than half of all your working hours."
    else:
        detail = f"{logged}: {p.remaining:,.0f} short for the self-employed deduction."
    counts = mark is not None and not changed
    return Item(
        "hours",
        "Hours criterion proof",
        counts,
        detail,
        reverse("owner:hours_year", args=[fy.year]),
        "Open hours",
        mark=mark if counts else None,
        can_mark=(
            (State.PROOF_KEPT, "Overview checked and saved"),
            (State.NOT_APPLICABLE, "I don't claim the deduction"),
        ),
    )


def check_year(fy: FiscalYear) -> ReadinessCheck:
    """Score a financial year.

    Args:
        fy: The year.

    Returns:
        The score: five points for an eenmanszaak or VOF, three for others.
    """
    items = [_bank(fy), _proof(fy), _corrections(fy)]
    if is_owner_business(fy.company):
        marks = {m.item: m for m in ReadinessMark.objects.filter(company=fy.company, year=fy.year)}
        items += [_private_use(fy, marks), _hours(fy, marks)]
    return ReadinessCheck(fy, tuple(items))


# --- Marks -------------------------------------------------------------------


def allowed_marks(item: str) -> tuple[str, ...]:
    """The states a person may give a point.

    Args:
        item: A ``ReadinessMark.Item`` value.

    Returns:
        The states; empty for a point that can't be marked.
    """
    return {
        MarkItem.PRIVATE_USE.value: (State.NOT_APPLICABLE.value,),
        MarkItem.HOURS.value: (State.PROOF_KEPT.value, State.NOT_APPLICABLE.value),
    }.get(item, ())


def mark(fy: FiscalYear, item: str, state: str, user: User | None) -> ReadinessMark | None:
    """Tick off a point by hand, or take the tick away.

    Args:
        fy: The year.
        item: A ``ReadinessMark.Item`` value.
        state: A ``ReadinessMark.State`` value, or empty to remove the mark.
        user: Who.

    Returns:
        The mark, or None when it was removed.

    Raises:
        ValueError: For a point or state that can't be marked, or a closed year.
    """
    if fy.is_closed:
        raise ValueError(f"{fy} is closed; reopen it to change the checks.")
    if not is_owner_business(fy.company) or (state and state not in allowed_marks(item)):
        raise ValueError("This check can't be ticked off by hand.")
    found = ReadinessMark.objects.filter(Q(company=fy.company, year=fy.year, item=item))
    if not state:
        for row in found:
            audit.record("readiness.unmark", obj=row, summary=f"Removed: {row}")
            row.delete()
        return None
    row, _ = ReadinessMark.objects.update_or_create(
        company=fy.company,
        year=fy.year,
        item=item,
        defaults={
            "account_id": fy.account_id,
            "state": state,
            "hours": hours_of(fy).total if item == MarkItem.HOURS else Decimal("0.00"),
            "marked_by": user,
        },
    )
    audit.record("readiness.mark", obj=row, summary=str(row))
    return row


def before_move(company: Company, moves_on: dt.date) -> ReadinessCheck:
    """The score of the last year before a move to a BV.

    Args:
        company: The eenmanszaak or VOF.
        moves_on: Date of the move; the balance sheet is that of the day before.

    Returns:
        The score. Nothing is saved: the plan may still have any date.
    """
    year = year_of(company, moves_on - dt.timedelta(days=1))
    fy = FiscalYear.objects.filter(company=company, year=year).first()
    if fy is None:
        start, end = year_bounds(company, year)
        fy = FiscalYear(
            company=company, account_id=company.account_id, year=year, start=start, end=end
        )
    return check_year(fy)
