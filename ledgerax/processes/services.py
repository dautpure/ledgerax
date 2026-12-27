"""Which processes apply to a company, and where each one stands.

Status comes from the compliance calendar: a process with ``kinds`` looks at
its deadlines there.

* **Overdue**: an open deadline is past.
* **Due**: an open deadline falls within :data:`DUE_WINDOW_DAYS` (6 weeks).
* **To do**: the next open deadline is further away.
* **Done**: nothing is open and a deadline was ticked off this year.
* Processes without deadlines show their badge ("When needed", "Weekly").
* Processes Ledgerax cannot do yet are **Coming soon**.

"Needs action" means overdue or due. "Done this year" counts every process
with a deadline ticked off this calendar year, even when the next one is due.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from django.db.models import Q

from ledgerax.compliance.models import ComplianceProfile, ComplianceTask
from ledgerax.compliance.timeline import Item, Timeline
from ledgerax.modules.rules import CompanyModules
from ledgerax.processes.catalogue import BY_KIND, PROCESSES
from ledgerax.processes.registry import SECTIONS, Process, section_slug
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.status import scheme_of

#: An open deadline within this many days counts as due ("needs action").
DUE_WINDOW_DAYS = 42

#: Card states that need action.
ACTION_STATES = frozenset({"overdue", "due"})


def applies(
    process: Process,
    company: Company,
    modules: CompanyModules,
    profile: ComplianceProfile | None,
    *,
    sees_payroll: bool = True,
) -> bool:
    """Whether a process applies to a company and may be shown to this user.

    Args:
        process: The process.
        company: The company.
        modules: The modules the company sees.
        profile: Its compliance settings, if saved.
        sees_payroll: Whether the user may see salaries.

    Returns:
        True when the module is on, the legal form fits, the compliance
        setting is set and the user may see it.
    """
    if process.payroll_only and not sees_payroll:
        return False
    if not modules.has(process.module):
        return False
    if process.forms and company.legal_form not in process.forms:
        return False
    if process.any_module and not any(modules.has(m) for m in process.any_module):
        return False
    if process.in_oss:
        scheme = scheme_of(company)
        return bool(scheme and scheme.oss_from)
    if process.profile_flag:
        return bool(profile and getattr(profile, process.profile_flag, None))
    return True


def applicable(
    company: Company, modules: CompanyModules, *, sees_payroll: bool = True
) -> list[Process]:
    """The processes that apply to a company, in catalogue order.

    Args:
        company: The company.
        modules: The modules it sees.
        sees_payroll: Whether the user may see salaries.

    Returns:
        The processes.
    """
    profile = ComplianceProfile.objects.filter(company=company).first()
    return [
        p for p in PROCESSES if applies(p, company, modules, profile, sees_payroll=sees_payroll)
    ]


@dataclass
class ProcessRow:
    """A process with its status for one company.

    Attributes:
        process: The process.
        state: ``overdue``, ``due``, ``todo``, ``done``, ``ongoing`` or ``coming_soon``.
        label: Status in words, e.g. "Q4 due 31 Jan".
        start_url: Where Start goes: the open deadline's screen, else the process's.
        done_this_year: A deadline was ticked off this calendar year.
        tasks: Its deadlines from this year on, by date.
        next_task: The first open deadline, if any.
    """

    process: Process
    state: str
    label: str
    start_url: str
    done_this_year: bool = False
    tasks: list[ComplianceTask] = field(default_factory=list)
    next_task: ComplianceTask | None = None

    @property
    def needs_action(self) -> bool:
        """True when overdue or due within the window."""
        return self.state in ACTION_STATES

    @property
    def filters(self) -> str:
        """Space-separated tabs the card shows under on the Processes page."""
        tags = ["all"]
        if self.needs_action:
            tags.append("action")
        if self.done_this_year:
            tags.append("done")
        if not self.process.built:
            tags.append("soon")
        return " ".join(tags)


@dataclass
class SectionBlock:
    """One section of the Processes page.

    Attributes:
        title: Section name.
        description: Line under the heading.
        rows: Its processes.
    """

    title: str
    description: str
    rows: list[ProcessRow]

    @property
    def action_count(self) -> int:
        """Processes in the section that need action."""
        return sum(1 for r in self.rows if r.needs_action)

    @property
    def anchor(self) -> str:
        """HTML id of the section."""
        return "section-" + section_slug(self.title)

    @property
    def key(self) -> str:
        """Its folder key on the Processes page (``?folder=sec-sales``)."""
        return "sec-" + section_slug(self.title)


@dataclass
class Board:
    """Everything the Processes page shows.

    Attributes:
        sections: Sections with at least one process.
        today: Reference date.
    """

    sections: list[SectionBlock]
    today: dt.date

    @property
    def rows(self) -> list[ProcessRow]:
        """All processes, in display order."""
        return [r for s in self.sections for r in s.rows]

    @property
    def overdue(self) -> int:
        """Processes with an overdue deadline."""
        return sum(1 for r in self.rows if r.state == "overdue")

    @property
    def due(self) -> int:
        """Processes due within the window, not yet overdue."""
        return sum(1 for r in self.rows if r.state == "due")

    @property
    def needs_action(self) -> int:
        """Overdue plus due."""
        return self.overdue + self.due

    @property
    def done_this_year(self) -> int:
        """Processes with a deadline ticked off this year."""
        return sum(1 for r in self.rows if r.done_this_year)

    @property
    def coming_soon(self) -> int:
        """Processes Ledgerax cannot do yet."""
        return sum(1 for r in self.rows if not r.process.built)

    def find(self, code: str) -> ProcessRow | None:
        """The row of one process.

        Args:
            code: Process code.

        Returns:
            The row, or None when the process does not apply.
        """
        return next((r for r in self.rows if r.process.code == code), None)


def _day(day: dt.date) -> str:
    """Format a date as "31 Jan".

    Args:
        day: The date.

    Returns:
        Day and short month.
    """
    return f"{day.day} {day:%b}"


def _status(
    process: Process, tasks: list[ComplianceTask], today: dt.date
) -> tuple[str, str, ComplianceTask | None, bool]:
    """Work out a process's state from its deadlines.

    Args:
        process: The process.
        tasks: Its deadlines, by date.
        today: Reference date.

    Returns:
        ``(state, label, next open task, done this year)``.
    """
    done = [
        t
        for t in tasks
        if t.status == ComplianceTask.Status.DONE
        and ((t.done_on and t.done_on.year == today.year) or t.due_date.year == today.year)
    ]
    if not process.built:
        return "coming_soon", "Coming soon", None, bool(done)
    nxt = next((t for t in tasks if t.status == ComplianceTask.Status.OPEN), None)
    if nxt is not None:
        period = f"{nxt.period_label} " if nxt.period_label else ""
        if nxt.due_date < today:
            return "overdue", f"Overdue · {period}{_day(nxt.due_date)}", nxt, bool(done)
        if (nxt.due_date - today).days <= DUE_WINDOW_DAYS:
            return (
                "due",
                f"{period}due {_day(nxt.due_date)}" if period else f"Due {_day(nxt.due_date)}",
                nxt,
                bool(done),
            )
        on = _day(nxt.due_date) if period else f"{_day(nxt.due_date)} {nxt.due_date.year}"
        return "todo", f"{period}due {on}" if period else f"Due {on}", nxt, bool(done)
    if done:
        last = max(done, key=lambda t: t.done_on or t.due_date)
        when = last.done_on or last.due_date
        period = f"{last.period_label} " if last.period_label else ""
        return "done", f"{period}done {_day(when)}" if period else f"Done {_day(when)}", None, True
    return "ongoing", process.badge, None, False


def build_board(
    company: Company,
    modules: CompanyModules,
    today: dt.date,
    *,
    sees_payroll: bool = True,
) -> Board:
    """Build the Processes page for a company.

    Call :func:`ledgerax.compliance.calendar.sync_calendar` first so the saved
    calendar is up to date.

    Args:
        company: The company.
        modules: The modules it sees.
        today: Reference date.
        sees_payroll: Whether the user may see salaries.

    Returns:
        The board.
    """
    processes = applicable(company, modules, sees_payroll=sees_payroll)
    kinds = {k for p in processes for k in p.kinds}
    by_kind: dict[str, list[ComplianceTask]] = {}
    if kinds:
        tasks = ComplianceTask.objects.filter(company=company, kind__in=kinds).filter(
            Q(status=ComplianceTask.Status.OPEN) | Q(due_date__gte=dt.date(today.year, 1, 1))
        )
        for task in tasks.order_by("due_date", "title"):
            by_kind.setdefault(task.kind, []).append(task)
    blocks = []
    for title, description in SECTIONS:
        rows = []
        for p in processes:
            if p.section != title:
                continue
            ptasks = sorted(
                (t for k in p.kinds for t in by_kind.get(k, [])), key=lambda t: t.due_date
            )
            state, label, nxt, done = _status(p, ptasks, today)
            start = (nxt.link if nxt and nxt.link else "") or p.start_url
            rows.append(ProcessRow(p, state, label, start, done, ptasks, nxt))
        if rows:
            blocks.append(SectionBlock(title, description, rows))
    return Board(blocks, today)


@dataclass(frozen=True)
class SidebarSummary:
    """What the sidebar shows next to a section heading.

    Attributes:
        count: Processes in the section for this company.
        due: Of those, how many need action.
    """

    count: int
    due: int


def sidebar_summary(
    company: Company,
    modules: CompanyModules,
    today: dt.date,
    *,
    sees_payroll: bool = True,
) -> dict[str, SidebarSummary]:
    """Process counts per section for the sidebar's badges and ⓘ buttons.

    Uses the saved calendar only (no sync), so it is cheap enough for every
    page: one query for the settings and one for the open deadlines.

    Args:
        company: The active company.
        modules: The modules it sees.
        today: Reference date.
        sees_payroll: Whether the user may see salaries.

    Returns:
        Section title -> summary; key ``"*"`` holds the totals.
    """
    processes = applicable(company, modules, sees_payroll=sees_payroll)
    kinds = {k for p in processes if p.built for k in p.kinds}
    soon = today + dt.timedelta(days=DUE_WINDOW_DAYS)
    due_kinds = set()
    if kinds:
        due_kinds = set(
            ComplianceTask.objects.filter(
                company=company,
                kind__in=kinds,
                status=ComplianceTask.Status.OPEN,
                due_date__lte=soon,
            ).values_list("kind", flat=True)
        )
    counts: dict[str, list[int]] = {}
    for p in processes:
        entry = counts.setdefault(p.section, [0, 0])
        entry[0] += 1
        if p.built and p.kinds & due_kinds:
            entry[1] += 1
    out = {title: SidebarSummary(c, d) for title, (c, d) in counts.items()}
    out["*"] = SidebarSummary(
        sum(c for c, _ in counts.values()), sum(d for _, d in counts.values())
    )
    return out


@dataclass(frozen=True)
class TimelineRow:
    """One line in the list under the process timeline.

    Attributes:
        item: The deadline on the timeline.
        process: The process it belongs to, if any.
        state: ``overdue``, ``due``, ``todo``, ``planned``, ``done`` or ``skipped``.
        start_url: Where Start goes.
    """

    item: Item
    process: Process | None
    state: str
    start_url: str

    @property
    def title(self) -> str:
        """The process name, or the deadline's own title."""
        return self.process.title if self.process else self.item.title

    @property
    def detail(self) -> str:
        """The deadline's title when it adds to the process name."""
        return self.item.title if self.process and self.item.title != self.process.title else ""

    @property
    def section(self) -> str:
        """Section of the process, or the calendar kind."""
        return self.process.section if self.process else self.item.kind

    @property
    def label(self) -> str:
        """Status in words."""
        return {
            "overdue": "Overdue",
            "due": "Due",
            "todo": "To do",
            "planned": "Planned",
            "done": "Done",
            "skipped": "Not applicable",
        }[self.state]


def month_rows(
    timeline: Timeline, month: dt.date, allowed: set[str] | None = None
) -> list[TimelineRow]:
    """The deadlines of one month on the process timeline.

    The current month also lists overdue deadlines of earlier months, so
    nothing late drops out of sight.

    Args:
        timeline: The timeline (see :func:`ledgerax.compliance.timeline.build_timeline`).
        month: First day of the month to list.
        allowed: Codes of the processes that apply; deadlines of other
            processes keep their own title and no process link.

    Returns:
        The rows, by date.
    """
    today = timeline.today
    current = (month.year, month.month) == (today.year, today.month)
    soon = today + dt.timedelta(days=DUE_WINDOW_DAYS)
    items: list[Item] = []
    for year in timeline.years:
        for m in year.months:
            if m.start == month:
                items += m.items
            elif current and m.start < month:
                items += [i for i in m.items if i.status == "overdue"]
    rows = []
    for item in sorted(items, key=lambda i: (i.due_date, i.title)):
        process = BY_KIND.get(item.kind_code)
        if process and allowed is not None and process.code not in allowed:
            process = None
        state = item.status
        if state == "open":
            state = "due" if item.due_date <= soon else "todo"
        start = item.link or (process.start_url if process else "")
        rows.append(TimelineRow(item, process, state, start))
    return rows


def parse_month(value: object, today: dt.date) -> dt.date:
    """Read a ``YYYY-MM`` query value.

    Args:
        value: The value (anything; bad input gives the current month).
        today: Reference date.

    Returns:
        The first day of that month.
    """
    try:
        year, month = (int(p) for p in str(value).split("-", 1))
        return dt.date(year, month, 1)
    except (TypeError, ValueError):
        return today.replace(day=1)


@dataclass(frozen=True)
class MonthDot:
    """One month of a folder's year strip.

    Attributes:
        month: First day of the month.
        state: ``done`` (all ticked off), ``overdue``, ``open`` or ``empty``.
        count: Deadlines in the month.
        open: Deadlines not yet done or skipped.
        titles: The deadlines, for the tooltip.
        current: True for this month.
    """

    month: dt.date
    state: str
    count: int
    open: int
    titles: str
    current: bool


def year_strip(rows: list[ProcessRow], today: dt.date) -> list[MonthDot]:
    """The twelve months of this year for some processes: what fell due and whether it is done.

    Args:
        rows: The processes of a folder.
        today: Local date.

    Returns:
        Twelve months, January first.
    """
    by_month: dict[int, dict[int, ComplianceTask]] = {}
    for row in rows:
        for t in row.tasks:
            if t.due_date.year == today.year:
                by_month.setdefault(t.due_date.month, {})[t.pk] = t
    dots = []
    for m in range(1, 13):
        tasks = sorted(by_month.get(m, {}).values(), key=lambda t: t.due_date)
        still = [t for t in tasks if t.status == ComplianceTask.Status.OPEN]
        if not tasks:
            state = "empty"
        elif not still:
            state = "done"
        elif any(t.due_date < today for t in still):
            state = "overdue"
        else:
            state = "open"
        dots.append(
            MonthDot(
                dt.date(today.year, m, 1),
                state,
                len(tasks),
                len(still),
                "; ".join(f"{t.title} ({t.due_date:%d %b})" for t in tasks),
                m == today.month,
            )
        )
    return dots
