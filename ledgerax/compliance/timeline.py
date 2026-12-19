"""The obligations timeline on the dashboard: deadlines per month over several years.

Each month of the range gets the deadlines due in it. Deadlines come from
two places:

* the saved compliance calendar (:class:`ComplianceTask`), which knows what
  was done, skipped or is still open; and
* :func:`ledgerax.compliance.calendar.projected_tasks` for dates the saved
  calendar does not cover. Future ones are shown as *planned*. Past ones that
  were never in the saved calendar (from before the company was added to
  Ledgerax, or before a setting such as payroll was switched on) are only
  shown when Ledgerax can see the work was done (a VAT return marked filed, a
  year closed); otherwise Ledgerax cannot know, so they are left out.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from ledgerax.compliance.calendar import projected_tasks
from ledgerax.compliance.models import ComplianceTask
from ledgerax.tenancy.models import Company

#: Years before and after the current one that the timeline shows by default.
DEFAULT_BACK = 1
DEFAULT_AHEAD = 1
#: The furthest the person can widen the timeline.
MAX_BACK = 10
MAX_AHEAD = 3

#: Order used to colour a month by its most urgent deadline.
URGENCY = ("overdue", "open", "planned", "done", "skipped")

STATUS_LABELS = {
    "overdue": "Overdue",
    "open": "To do",
    "planned": "Planned",
    "done": "Done",
    "skipped": "Not applicable",
}

KIND_LABELS = dict(ComplianceTask.Kind.choices)


@dataclass(frozen=True)
class Item:
    """One deadline on the timeline.

    Attributes:
        title: What to do.
        due_date: Deadline.
        status: ``overdue``, ``open``, ``planned``, ``done`` or ``skipped``.
        kind: Readable kind of obligation.
        link: In-app path, if any.
        kind_code: The :class:`ComplianceTask` kind code, e.g. ``vat``.
    """

    title: str
    due_date: dt.date
    status: str
    kind: str
    link: str = ""
    kind_code: str = ""

    @property
    def status_label(self) -> str:
        """The status in words."""
        return STATUS_LABELS[self.status]


@dataclass
class Month:
    """One month column.

    Attributes:
        start: First day of the month.
        items: Deadlines due in the month, by date.
        is_current: True for the month containing today.
        tracked: False for months before the company was added to Ledgerax.
    """

    start: dt.date
    items: list[Item] = field(default_factory=list)
    is_current: bool = False
    tracked: bool = True

    @property
    def state(self) -> str:
        """The most urgent status in the month ("" when it has no deadlines)."""
        statuses = {i.status for i in self.items}
        return next((s for s in URGENCY if s in statuses), "")

    @property
    def open_count(self) -> int:
        """Deadlines still to do (open, overdue or planned)."""
        return sum(1 for i in self.items if i.status in ("overdue", "open", "planned"))


@dataclass
class Year:
    """Twelve months of one calendar year.

    Attributes:
        year: The calendar year.
        months: Its months, January first.
    """

    year: int
    months: list[Month]


@dataclass
class Timeline:
    """The whole timeline.

    Attributes:
        years: The years shown, oldest first.
        back: Years shown before the current one.
        ahead: Years shown after the current one.
        tracked_from: The day the company was added to Ledgerax.
        today: Reference date.
    """

    years: list[Year]
    back: int
    ahead: int
    tracked_from: dt.date | None
    today: dt.date

    @property
    def month_count(self) -> int:
        """Number of month columns."""
        return 12 * len(self.years)

    @property
    def first(self) -> dt.date:
        """First day shown."""
        return dt.date(self.years[0].year, 1, 1)

    @property
    def last(self) -> dt.date:
        """Last day shown."""
        return dt.date(self.years[-1].year, 12, 31)

    def position(self, day: dt.date) -> float:
        """Where a date falls on the bar, as a percentage from the left.

        Args:
            day: The date.

        Returns:
            0 to 100, clamped to the range shown.
        """
        if day < self.first:
            return 0.0
        if day > self.last:
            return 100.0
        months = (day.year - self.first.year) * 12 + day.month - 1
        next_month = dt.date(day.year + day.month // 12, day.month % 12 + 1, 1)
        days = (next_month - dt.date(day.year, day.month, 1)).days
        return round((months + (day.day - 1) / days) / self.month_count * 100, 3)

    @property
    def today_pct(self) -> float:
        """Position of today on the bar."""
        return self.position(self.today)

    @property
    def tracked_pct(self) -> float:
        """Position of the day the company was added (0 when before the range)."""
        return self.position(self.tracked_from) if self.tracked_from else 0.0

    @property
    def can_go_back(self) -> bool:
        """Whether one more year back is allowed."""
        return self.back < MAX_BACK

    @property
    def can_go_ahead(self) -> bool:
        """Whether one more year ahead is allowed."""
        return self.ahead < MAX_AHEAD

    @property
    def is_default(self) -> bool:
        """True for the standard three-year view."""
        return (self.back, self.ahead) == (DEFAULT_BACK, DEFAULT_AHEAD)


def clamp_range(back: object, ahead: object) -> tuple[int, int]:
    """Turn query-string values into a valid range.

    Args:
        back: Requested years back (any value; bad input gives the default).
        ahead: Requested years ahead.

    Returns:
        ``(back, ahead)`` within 0..:data:`MAX_BACK` and 0..:data:`MAX_AHEAD`.
    """

    def _int(value: object, default: int, top: int) -> int:
        """Parse one value."""
        try:
            number = int(str(value))
        except ValueError:
            return default
        return min(max(number, 0), top)

    return _int(back, DEFAULT_BACK, MAX_BACK), _int(ahead, DEFAULT_AHEAD, MAX_AHEAD)


def _saved_status(task: ComplianceTask, today: dt.date) -> str:
    """Timeline status of a saved task.

    Args:
        task: The task.
        today: Reference date.

    Returns:
        The status key.
    """
    if task.status == ComplianceTask.Status.DONE:
        return "done"
    if task.status == ComplianceTask.Status.SKIPPED:
        return "skipped"
    return "overdue" if task.due_date < today else "open"


def build_timeline(
    company: Company,
    today: dt.date,
    back: int = DEFAULT_BACK,
    ahead: int = DEFAULT_AHEAD,
) -> Timeline:
    """Collect a company's deadlines per month from ``back`` years ago to ``ahead`` years on.

    Call :func:`ledgerax.compliance.calendar.sync_calendar` first so the saved
    calendar is up to date.

    Args:
        company: The company.
        today: Reference date.
        back: Whole years before the current one.
        ahead: Whole years after the current one.

    Returns:
        The timeline.
    """
    first = dt.date(today.year - back, 1, 1)
    last = dt.date(today.year + ahead, 12, 31)
    tracked_from = company.created_at.date() if company.created_at else None
    items: list[Item] = []
    saved_keys: set[str] = set()
    for task in ComplianceTask.objects.filter(
        company=company, due_date__gte=first, due_date__lte=last
    ):
        if task.key:
            saved_keys.add(task.key)
        items.append(
            Item(
                task.title,
                task.due_date,
                _saved_status(task, today),
                KIND_LABELS.get(task.kind, ""),
                task.link,
                task.kind,
            )
        )
    for w in projected_tasks(company, first, last):
        if w.key in saved_keys:
            continue
        if w.done:
            status = "done"
        elif w.due_date > today:
            status = "planned"
        else:
            continue  # never in the calendar: Ledgerax can't tell whether it was done
        items.append(Item(w.title, w.due_date, status, KIND_LABELS.get(w.kind, ""), w.link, w.kind))
    by_month: dict[tuple[int, int], list[Item]] = {}
    for item in sorted(items, key=lambda i: (i.due_date, i.title)):
        by_month.setdefault((item.due_date.year, item.due_date.month), []).append(item)
    years = []
    for year in range(first.year, last.year + 1):
        months = []
        for m in range(1, 13):
            start = dt.date(year, m, 1)
            months.append(
                Month(
                    start=start,
                    items=by_month.get((year, m), []),
                    is_current=(year, m) == (today.year, today.month),
                    tracked=tracked_from is None
                    or (year, m) >= (tracked_from.year, tracked_from.month),
                )
            )
        years.append(Year(year, months))
    return Timeline(years, back, ahead, tracked_from, today)
