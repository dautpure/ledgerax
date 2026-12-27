"""The building blocks of a process and the sections that group them.

Processes are plain, frozen data so the catalogue reads like a document and
a new process needs no migration. A process links to the compliance calendar
through ``kinds``: the :class:`~ledgerax.compliance.models.ComplianceTask`
kinds whose deadlines belong to it. Those deadlines give the process its
status (overdue, due, done) and put it on the process timeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.urls import NoReverseMatch, reverse

#: Sections in display order, with the line shown under each heading. They
#: mirror the sidebar; "Company & group" holds governance work that has no
#: sidebar section of its own.
SECTIONS: tuple[tuple[str, str], ...] = (
    ("Sales", "Customers, invoices and getting paid"),
    ("Purchases", "Suppliers, bills and receipts"),
    ("Bookkeeping", "Day-to-day recording: bank, ledger, assets"),
    ("Accounting", "Periodic and compliance work: VAT, year-end, taxes, dividends"),
    ("Team", "Hours and the people who work for you"),
    ("Payroll", "Salaries, wage tax and the DGA"),
    ("Company & group", "Governance, shareholders and the group"),
)

SECTION_TITLES: tuple[str, ...] = tuple(title for title, _ in SECTIONS)

#: Sidebar sections whose items are only for people who may see salaries.
PAYROLL_SECTIONS = frozenset({"Payroll"})


@dataclass(frozen=True)
class Document:
    """The document a process produces.

    Attributes:
        official: Its Dutch name, as the tax office, KvK or an accountant calls it.
        english: The English name.
        used_for: What the document is used for, in one or two sentences.
        kept: How long and where it is kept.
    """

    official: str
    english: str
    used_for: str = ""
    kept: str = "7 years, in Documents"


@dataclass(frozen=True)
class Step:
    """One step of a process in Ledgerax.

    Attributes:
        title: What to do.
        detail: Where to click or what to check.
        url_name: URL name of the screen where the step is done; empty for a
            step outside Ledgerax, such as filing in Mijn Belastingdienst.
        link_label: Text of the link to that screen.
    """

    title: str
    detail: str = ""
    url_name: str = ""
    link_label: str = ""

    @property
    def url(self) -> str:
        """The step's screen, or "" when it has none."""
        return _reverse(self.url_name)


@dataclass(frozen=True)
class Process:
    """A piece of business work a company has to do.

    Attributes:
        code: Stable identifier, used in the URL.
        title: Name shown on the card, verb first ("File the VAT return").
        section: One of :data:`SECTION_TITLES`.
        summary: What it is, in one or two plain sentences.
        frequency: How often and by when, e.g. "Quarterly, by the last day of
            the next month".
        why: Why it applies to this kind of company.
        document: The document it produces, if any.
        steps: The steps in Ledgerax, in order.
        url_name: URL name of the screen the Start button opens.
        start_label: Name of that screen, e.g. "VAT returns".
        badge: Status shown when the process has no deadlines, e.g. "When needed".
        module: Module that must be on for the company (see
            :mod:`ledgerax.modules.rules`); empty for every company.
        forms: Legal forms it applies to; empty for every form.
        profile_flag: A :class:`~ledgerax.compliance.models.ComplianceProfile`
            field that must be set, e.g. ``files_icp``.
        any_module: Modules of which one is enough, on top of ``module``.
        in_oss: Only for a company in the EU one-stop shop.
        kinds: Compliance calendar kinds whose deadlines belong to it.
        built: False while Ledgerax does not support it yet ("Coming soon").
        payroll_only: Only for people who may see salaries.
        keywords: Extra search words, Dutch terms welcome.
    """

    code: str
    title: str
    section: str
    summary: str
    frequency: str
    why: str = ""
    document: Document | None = None
    steps: tuple[Step, ...] = ()
    url_name: str = ""
    start_label: str = ""
    badge: str = "Ongoing"
    module: str = ""
    forms: frozenset[str] = field(default_factory=frozenset)
    profile_flag: str = ""
    any_module: frozenset[str] = field(default_factory=frozenset)
    in_oss: bool = False
    kinds: frozenset[str] = field(default_factory=frozenset)
    built: bool = True
    payroll_only: bool = False
    keywords: tuple[str, ...] = ()

    @property
    def start_url(self) -> str:
        """The screen the Start button opens, or "" when there is none."""
        return _reverse(self.url_name) if self.built else ""

    @property
    def is_dated(self) -> bool:
        """True when the compliance calendar gives the process deadlines."""
        return bool(self.kinds)

    @property
    def search_text(self) -> str:
        """Lower-case text the search box on the Processes page looks in."""
        parts = [self.title, self.summary, self.section, *self.keywords]
        if self.document:
            parts += [self.document.official, self.document.english]
        return " ".join(parts).lower()


def _reverse(url_name: str) -> str:
    """Resolve a URL name without arguments.

    Args:
        url_name: The name, or "".

    Returns:
        The path, or "" for an empty or unknown name.
    """
    if not url_name:
        return ""
    try:
        return reverse(url_name)
    except NoReverseMatch:
        return ""


def section_slug(title: str) -> str:
    """URL-safe name of a section, e.g. "company-group".

    Args:
        title: Section title.

    Returns:
        The slug.
    """
    return title.lower().replace(" & ", "-").replace(" ", "-")


def section_by_slug(slug: str) -> str | None:
    """Find a section title from its slug.

    Args:
        slug: As made by :func:`section_slug`.

    Returns:
        The title, or None.
    """
    return next((t for t in SECTION_TITLES if section_slug(t) == slug), None)
