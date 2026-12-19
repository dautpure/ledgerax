"""Documents that processes generated, by process, year and period, with their versions.

Generated files are ordinary attachments (see :mod:`ledgerax.attachments`)
that carry the process code, the period they cover and a version number.
Nothing is overwritten: when a document is made again, the new version
becomes current and the older ones stay, marked "replaced by vN".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from django.db.models import Q, QuerySet

from ledgerax.attachments.models import Attachment
from ledgerax.attachments.registry import TARGETS
from ledgerax.processes.catalogue import BY_CODE
from ledgerax.processes.registry import SECTIONS, Process, section_slug
from ledgerax.tenancy.models import Company

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def period_label(period: str) -> str:
    """A period code in words: ``2026-03`` is "Mar 2026", ``2026-Q4`` is "Q4 2026".

    Args:
        period: ``YYYY``, ``YYYY-MM`` or ``YYYY-Qn``.

    Returns:
        The label (the code itself when it has another shape).
    """
    year, _, rest = period.partition("-")
    if not rest:
        return year
    if rest.isdigit() and 1 <= int(rest) <= 12:
        return f"{MONTHS[int(rest) - 1]} {year}"
    return f"{rest} {year}"


def visible(company: Company, codes: Iterable[str], *, sees_payroll: bool) -> QuerySet[Attachment]:
    """Generated files of a company that the user may see, for some processes.

    Args:
        company: The active company.
        codes: Process codes that apply to the company (from the board).
        sees_payroll: Whether the user may see payroll records.

    Returns:
        Files, every version included.
    """
    allowed = Q()
    for t in TARGETS.values():
        if sees_payroll or not t.payroll:
            app_label, model = t.label.split(".")
            allowed |= Q(content_type__app_label=app_label, content_type__model=model)
    return (
        Attachment.objects.filter(company=company, generated=True, process__in=list(codes))
        .exclude(period="")
        .filter(allowed)
        .select_related("uploaded_by", "content_type")
    )


@dataclass
class Version:
    """One version of a generated document.

    Attributes:
        file: The attachment.
        replaced_by: The version that replaced it, or None.
    """

    file: Attachment
    replaced_by: int | None = None

    @property
    def current(self) -> bool:
        """True for the version that is in use."""
        return not self.file.is_removed

    @property
    def state(self) -> str:
        """``current``, ``replaced`` or ``withdrawn`` (undone without a new version)."""
        if self.current:
            return "current"
        return "replaced" if self.replaced_by else "withdrawn"


@dataclass
class Doc:
    """One document (one source, e.g. one employee's payslip) with all its versions.

    Attributes:
        versions: Newest first.
    """

    versions: list[Version]

    @property
    def latest(self) -> Version:
        """The newest version."""
        return self.versions[0]


def documents(files: Iterable[Attachment]) -> list[Doc]:
    """Group files into documents and work out which version replaced which.

    Args:
        files: Generated files (any order).

    Returns:
        Documents, by name of their newest version.
    """
    groups: dict[tuple[int, int, str], list[Attachment]] = {}
    for f in files:
        groups.setdefault((f.content_type_id, f.object_id, f.reference), []).append(f)
    out: list[Doc] = []
    for group in groups.values():
        group.sort(key=lambda a: (a.version or 0, a.uploaded_at), reverse=True)
        versions: list[Version] = []
        newer: int | None = None
        for a in group:
            replaced = newer if a.is_removed and newer is not None else None
            versions.append(Version(a, replaced_by=replaced))
            newer = a.version
        out.append(Doc(versions))
    out.sort(key=lambda d: d.latest.file.name)
    return out


@dataclass
class PeriodNode:
    """A period folder: e.g. "Mar 2026".

    Attributes:
        code: Period code (``2026-03``).
        files: Number of files in it (every version).
    """

    code: str
    files: int = 0

    @property
    def label(self) -> str:
        """The period in words."""
        return period_label(self.code)


@dataclass
class YearNode:
    """A year folder of a process."""

    year: str
    periods: list[PeriodNode] = field(default_factory=list)

    @property
    def files(self) -> int:
        """Files in the year."""
        return sum(p.files for p in self.periods)


@dataclass
class ProcessNode:
    """A process folder with its years."""

    process: Process
    years: list[YearNode] = field(default_factory=list)

    @property
    def files(self) -> int:
        """Files made by the process."""
        return sum(y.files for y in self.years)


@dataclass
class SectionNode:
    """A section folder (Sales, Payroll...) with its processes."""

    title: str
    processes: list[ProcessNode] = field(default_factory=list)

    @property
    def slug(self) -> str:
        """Section slug."""
        return section_slug(self.title)

    @property
    def files(self) -> int:
        """Files in the section."""
        return sum(p.files for p in self.processes)


def tree(files: QuerySet[Attachment]) -> list[SectionNode]:
    """Section → process → year → period folders, with file counts, newest year first.

    Args:
        files: Generated files the user may see.

    Returns:
        Sections in sidebar order; empty folders are left out.
    """
    counts: dict[tuple[str, str], int] = {}
    for code, period in files.values_list("process", "period"):
        counts[(code, period)] = counts.get((code, period), 0) + 1
    by_process: dict[str, dict[str, dict[str, int]]] = {}
    for (code, period), n in counts.items():
        if code in BY_CODE:
            years = by_process.setdefault(code, {})
            years.setdefault(period[:4], {})[period] = n
    sections: list[SectionNode] = []
    for title, _description in SECTIONS:
        node = SectionNode(title)
        for code, years in by_process.items():
            process = BY_CODE[code]
            if process.section != title:
                continue
            pnode = ProcessNode(process)
            for year in sorted(years, reverse=True):
                periods = [PeriodNode(p, n) for p, n in sorted(years[year].items(), reverse=True)]
                pnode.years.append(YearNode(year, periods))
            node.processes.append(pnode)
        if node.processes:
            node.processes.sort(key=lambda p: p.process.title)
            sections.append(node)
    return sections


@dataclass
class PanelPeriod:
    """The documents of one period, for the process panel."""

    code: str
    docs: list[Doc]

    @property
    def label(self) -> str:
        """The period in words."""
        return period_label(self.code)


def for_panel(files: QuerySet[Attachment], code: str, limit: int = 4) -> list[PanelPeriod]:
    """A process's latest periods with their documents and versions.

    Args:
        files: Generated files the user may see.
        code: Process code.
        limit: How many periods to show.

    Returns:
        Periods, newest first.
    """
    mine = files.filter(process=code)
    periods = list(mine.order_by("-period").values_list("period", flat=True).distinct()[:limit])
    return [PanelPeriod(p, documents(mine.filter(period=p))) for p in periods]
