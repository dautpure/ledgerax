"""Load, render and search the help center and academy Markdown.

Content lives in ``docs/help/*.md`` (one page per feature) and
``docs/academy/<course>/`` (``index.md`` for the course, one file per lesson).
Every file starts with YAML front matter::

    ---
    title: Invoices
    summary: Bill a customer, number the invoice and post it to the books.
    section: Sales                # help pages only, one of SECTIONS
    screens: [sales:invoices]     # help pages: URL names whose "Help" button opens it
    keywords: [factuur]           # extra search words, Dutch terms welcome
    ---

The same files build the MkDocs site, so links between pages are ordinary
relative ``.md`` links; :class:`_LinkRewriter` turns them into in-app URLs.
The loaded :class:`Library` is cached; with ``DEBUG`` on it reloads when a
file changes, so writers see their edits straight away.
"""

from __future__ import annotations

import html
import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

import markdown
import yaml
from django.conf import settings
from django.utils.html import strip_tags
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor

#: Help center sections in display order. A help page's ``section`` must be one of these.
SECTIONS: tuple[str, ...] = (
    "Getting started",
    "Sales",
    "Purchases",
    "Bank and VAT",
    "Bookkeeping",
    "Year-end and tax",
    "Payroll and DGA",
    "Settings and access",
)

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_WORD = re.compile(r"[\w€%-]+", re.UNICODE)


def docs_root() -> Path:
    """Return the folder that holds ``help/`` and ``academy/``.

    Returns:
        ``settings.LEDGERAX_DOCS_DIR`` when set, else ``<repo>/docs``.
    """
    configured = getattr(settings, "LEDGERAX_DOCS_DIR", None)
    return Path(configured) if configured else Path(settings.BASE_DIR) / "docs"


@dataclass(frozen=True, kw_only=True)
class Document:
    """A rendered Markdown file.

    Attributes:
        kind: ``help``, ``course`` or ``lesson``.
        slug: URL slug (file name without ``.md``; for a course, the folder).
        path: Path relative to the docs root, e.g. ``help/invoices.md``.
        title: Page title from the front matter.
        summary: One-sentence description for lists and search results.
        keywords: Extra search words.
        html: Rendered body (trusted: it comes from the repository).
        text: Plain text of the body, for search and the AI assistant.
        headings: ``(anchor, title)`` of each level-2 heading, for the page index.
        url: In-app URL of the page.
    """

    kind: str
    slug: str
    path: str
    title: str
    summary: str
    keywords: tuple[str, ...] = ()
    html: str = ""
    text: str = ""
    headings: tuple[tuple[str, str], ...] = ()
    url: str = ""


@dataclass(frozen=True, kw_only=True)
class HelpPage(Document):
    """One help center page: a feature, its business process and its steps.

    Attributes:
        section: One of :data:`SECTIONS`.
        order: Position inside the section (lower first).
        screens: Django URL names whose "Help" button opens this page.
        audience: Who uses the screen, shown as a badge (empty for everyone).
    """

    section: str = ""
    order: int = 100
    screens: tuple[str, ...] = ()
    audience: str = ""


@dataclass(frozen=True, kw_only=True)
class Lesson(Document):
    """One short academy lesson.

    Attributes:
        course: Slug of the course the lesson belongs to.
        number: Position in the course, from 1.
        minutes: Estimated reading-and-doing time.
    """

    course: str = ""
    number: int = 0
    minutes: int = 5


@dataclass(frozen=True, kw_only=True)
class Course(Document):
    """An academy course: a functional need taught in a few short lessons.

    Attributes:
        order: Position in the academy (lower first).
        level: ``Basics``, ``Intermediate`` or ``Advanced``.
        audience: Who the course is for, in plain words.
        help_pages: Slugs of the help pages to keep at hand.
        lessons: The lessons in order.
    """

    order: int = 100
    level: str = "Basics"
    audience: str = ""
    help_pages: tuple[str, ...] = ()
    lessons: tuple[Lesson, ...] = field(default_factory=tuple)

    @property
    def minutes(self) -> int:
        """Total estimated time of all lessons.

        Returns:
            Minutes.
        """
        return sum(lesson.minutes for lesson in self.lessons)


@dataclass(frozen=True)
class SearchHit:
    """One search result.

    Attributes:
        document: The page, course or lesson found.
        score: Relevance; higher is better.
        snippet: HTML-escaped extract with the search words in ``<mark>``.
    """

    document: Document
    score: int
    snippet: str


@dataclass
class Library:
    """Everything the help center and academy show.

    Attributes:
        pages: Help pages by slug.
        courses: Courses in academy order.
        screens: Django URL name to help page slug.
    """

    pages: dict[str, HelpPage]
    courses: list[Course]
    screens: dict[str, str]

    def sections(self) -> list[tuple[str, list[HelpPage]]]:
        """Group the help pages by section, in display order.

        Returns:
            ``(section, pages)`` pairs; empty sections are left out.
        """
        grouped: list[tuple[str, list[HelpPage]]] = []
        for name in SECTIONS:
            pages = sorted(
                (p for p in self.pages.values() if p.section == name),
                key=lambda p: (p.order, p.title),
            )
            if pages:
                grouped.append((name, pages))
        return grouped

    def course(self, slug: str) -> Course | None:
        """Find a course by slug.

        Args:
            slug: Course folder name.

        Returns:
            The course, or None.
        """
        return next((c for c in self.courses if c.slug == slug), None)

    def courses_for_page(self, slug: str) -> list[Course]:
        """List the courses that point to a help page.

        Args:
            slug: Help page slug.

        Returns:
            Courses whose ``help_pages`` include the page.
        """
        return [c for c in self.courses if slug in c.help_pages]

    def documents(self) -> list[Document]:
        """Every help page, course and lesson.

        Returns:
            Help pages first, then each course followed by its lessons.
        """
        docs: list[Document] = list(self.pages.values())
        for course in self.courses:
            docs.append(course)
            docs.extend(course.lessons)
        return docs

    def search(self, query: str, limit: int = 20) -> list[SearchHit]:
        """Find pages, courses and lessons that contain every word of the query.

        Matches in the title count most, then exact keywords, words inside
        keywords, summary, headings and body text. Words shorter than two characters are ignored.

        Args:
            query: What the user typed.
            limit: Most results to return.

        Returns:
            Hits, best first.
        """
        terms = [t.lower() for t in _WORD.findall(query) if len(t) >= 2]
        if not terms:
            return []
        hits = []
        for doc in self.documents():
            score = _score(doc, terms)
            if score:
                hits.append(SearchHit(doc, score, _snippet(doc, terms)))
        hits.sort(key=lambda h: (-h.score, h.document.kind != "help", h.document.title))
        return hits[:limit]


def _score(doc: Document, terms: list[str]) -> int:
    """Score a document for the search terms (0 when a term is missing).

    Args:
        doc: The document.
        terms: Lower-case search words.

    Returns:
        The relevance score.
    """
    title = doc.title.lower()
    exact = {k.lower() for k in doc.keywords} | set(_WORD.findall(title))
    keywords = " ".join(doc.keywords).lower()
    summary = doc.summary.lower()
    headings = " ".join(h for _, h in doc.headings).lower()
    body = doc.text.lower()
    total = 0
    for term in terms:
        score = (
            10 * (term in title)
            + 8 * (term in exact)
            + 3 * (term in keywords)
            + 4 * (term in summary)
            + 3 * (term in headings)
            + min(body.count(term), 5)
        )
        if not score:
            return 0
        total += score
    return total


def _snippet(doc: Document, terms: list[str], width: int = 180) -> str:
    """Cut an extract around the first search word and mark the words.

    Args:
        doc: The document.
        terms: Lower-case search words.
        width: Approximate length of the extract.

    Returns:
        HTML-escaped text with ``<mark>`` around each search word.
    """
    text = " ".join(doc.text.split())
    lower = text.lower()
    positions = [lower.find(t) for t in terms if lower.find(t) >= 0]
    if positions:
        start = max(min(positions) - width // 3, 0)
        extract = text[start : start + width]
        prefix = "…" if start else ""
        suffix = "…" if start + width < len(text) else ""
    else:
        extract, prefix, suffix = doc.summary, "", ""
    marked = html.escape(prefix + extract + suffix)
    for term in sorted(set(terms), key=len, reverse=True):
        marked = re.sub(
            f"({re.escape(html.escape(term))})", r"<mark>\1</mark>", marked, flags=re.IGNORECASE
        )
    return marked


def url_for_path(path: str) -> str | None:
    """Map a docs-relative Markdown path to its in-app URL.

    Args:
        path: Path relative to the docs root, e.g. ``help/bank.md`` or
            ``academy/vat/02-rates.md``.

    Returns:
        The in-app URL, or None when the file is not part of the help center
        or academy (architecture and operations docs only live in MkDocs).
    """
    parts = path.split("/")
    if len(parts) == 2 and parts[0] == "help" and parts[1].endswith(".md"):
        return f"/help/{parts[1][:-3]}/"
    if len(parts) == 3 and parts[0] == "academy" and parts[2].endswith(".md"):
        if parts[2] == "index.md":
            return f"/academy/{parts[1]}/"
        return f"/academy/{parts[1]}/{parts[2][:-3]}/"
    return None


class _LinkRewriter(Treeprocessor):
    """Turn relative ``.md`` links into in-app URLs and mark external links."""

    def __init__(self, md: markdown.Markdown, source: str) -> None:
        """Remember the source path to resolve relative links against.

        Args:
            md: The Markdown instance.
            source: Path of the file being rendered, relative to the docs root.
        """
        super().__init__(md)
        self.source = source
        self.broken: list[str] = []

    def run(self, root: Element) -> None:
        """Rewrite every ``<a href>`` in the tree.

        Args:
            root: The rendered document tree.
        """
        for a in root.iter("a"):
            href = a.get("href", "")
            if href.startswith(("http://", "https://", "mailto:")):
                a.set("target", "_blank")
                a.set("rel", "noopener")
                continue
            target, _, anchor = href.partition("#")
            if not target.endswith(".md"):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(self.source), target))
            url = url_for_path(resolved)
            if url is None:
                self.broken.append(href)
                url = "/help/"
            a.set("href", url + (f"#{anchor}" if anchor else ""))


class _LinkExtension(Extension):
    """Markdown extension that installs :class:`_LinkRewriter`."""

    def __init__(self, source: str) -> None:
        """Store the source path.

        Args:
            source: Path of the file being rendered, relative to the docs root.
        """
        super().__init__()
        self.source = source
        self.processor: _LinkRewriter | None = None

    def extendMarkdown(self, md: markdown.Markdown) -> None:  # noqa: N802 - Markdown API name
        """Register the link rewriter after the inline patterns ran.

        Args:
            md: The Markdown instance.
        """
        self.processor = _LinkRewriter(md, self.source)
        md.treeprocessors.register(self.processor, "ledgerax_links", 5)


def render(body: str, source: str) -> tuple[str, tuple[tuple[str, str], ...], list[str]]:
    """Render Markdown to HTML the way the MkDocs site does.

    Args:
        body: Markdown without front matter.
        source: Path relative to the docs root, for resolving links.

    Returns:
        The HTML, the level-2 headings as ``(anchor, title)``, and any link
        that points outside the help center and academy.
    """
    links = _LinkExtension(source)
    md = markdown.Markdown(
        extensions=["extra", "admonition", "sane_lists", "toc", links],
        extension_configs={"toc": {"permalink": False}},
    )
    out = md.convert(body)
    tokens: list[dict[str, Any]] = getattr(md, "toc_tokens", [])
    headings: list[tuple[str, str]] = []
    for top in tokens:  # the level-1 title, its children are level 2
        headings.extend(
            (child["id"], html.unescape(child["name"])) for child in top.get("children", [])
        )
    # Drop the level-1 title: the page template shows it.
    out = re.sub(r"\A\s*<h1[^>]*>.*?</h1>\s*", "", out, count=1, flags=re.DOTALL)
    broken = links.processor.broken if links.processor else []
    return out, tuple(headings), broken


def split_front_matter(raw: str) -> tuple[dict[str, Any], str]:
    """Split a file into its YAML front matter and Markdown body.

    Args:
        raw: The file content.

    Returns:
        The front matter (empty when missing) and the body.
    """
    match = _FRONT_MATTER.match(raw)
    if not match:
        return {}, raw
    meta = yaml.safe_load(match.group(1)) or {}
    return meta, raw[match.end() :]


def _base(kind: str, slug: str, path: Path, root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read and render a file into the fields every :class:`Document` has.

    Args:
        kind: Document kind.
        slug: Its slug.
        path: Absolute file path.
        root: The docs root.

    Returns:
        The front matter and the common constructor arguments.

    Raises:
        ValueError: When the front matter is not valid YAML or has no ``title``.
    """
    rel = path.relative_to(root).as_posix()
    try:
        meta, body = split_front_matter(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{rel}: invalid front matter: {exc}") from exc
    if not meta.get("title"):
        raise ValueError(f"{rel}: front matter needs a title")
    rendered, headings, _ = render(body, rel)
    return meta, {
        "kind": kind,
        "slug": slug,
        "path": rel,
        "title": str(meta["title"]),
        "summary": str(meta.get("summary", "")),
        "keywords": tuple(str(k) for k in meta.get("keywords", ())),
        "html": rendered,
        "text": " ".join(strip_tags(rendered).split()),
        "headings": headings,
        "url": url_for_path(rel) or "",
    }


def load(root: Path | None = None) -> Library:
    """Read every help page and course from disk.

    Args:
        root: Docs root; defaults to :func:`docs_root`.

    Returns:
        The library.
    """
    root = root or docs_root()
    pages: dict[str, HelpPage] = {}
    screens: dict[str, str] = {}
    for path in sorted((root / "help").glob("*.md")):
        meta, common = _base("help", path.stem, path, root)
        page = HelpPage(
            **common,
            section=str(meta.get("section", SECTIONS[0])),
            order=int(meta.get("order", 100)),
            screens=tuple(meta.get("screens", ())),
            audience=str(meta.get("audience", "")),
        )
        pages[page.slug] = page
        for screen in page.screens:
            screens.setdefault(screen, page.slug)
    courses: list[Course] = []
    for folder in sorted(p for p in (root / "academy").glob("*") if p.is_dir()):
        index = folder / "index.md"
        if not index.exists():
            continue
        lessons = []
        for number, path in enumerate(sorted(folder.glob("[0-9]*.md")), start=1):
            meta, common = _base("lesson", path.stem, path, root)
            lessons.append(
                Lesson(
                    **common,
                    course=folder.name,
                    number=number,
                    minutes=int(meta.get("minutes", 5)),
                )
            )
        meta, common = _base("course", folder.name, index, root)
        courses.append(
            Course(
                **common,
                order=int(meta.get("order", 100)),
                level=str(meta.get("level", "Basics")),
                audience=str(meta.get("audience", "")),
                help_pages=tuple(meta.get("help_pages", ())),
                lessons=tuple(lessons),
            )
        )
    courses.sort(key=lambda c: (c.order, c.title))
    return Library(pages=pages, courses=courses, screens=screens)


_cache: dict[str, Any] = {}


def _stamp(root: Path) -> float:
    """Latest modification time of any Markdown file under the help and academy folders.

    Args:
        root: The docs root.

    Returns:
        The newest mtime, or 0 when there are no files.
    """
    files = [*(root / "help").glob("*.md"), *(root / "academy").glob("*/*.md")]
    return max((f.stat().st_mtime for f in files), default=0.0)


def library() -> Library:
    """Return the cached library, reloading on file changes when ``DEBUG`` is on.

    Returns:
        The library.
    """
    root = docs_root()
    stamp = _stamp(root) if settings.DEBUG else 0.0
    key = str(root)
    cached = _cache.get(key)
    if cached is None or cached[0] != stamp:
        cached = (stamp, load(root))
        _cache[key] = cached
    lib: Library = cached[1]
    return lib


def help_for_view(view_name: str | None) -> HelpPage | None:
    """Find the help page for a screen.

    Args:
        view_name: The resolved Django URL name, e.g. ``sales:invoices``.

    Returns:
        The help page that lists the screen, or None.
    """
    if not view_name:
        return None
    lib = library()
    slug = lib.screens.get(view_name)
    return lib.pages.get(slug) if slug else None


def corpus() -> list[dict[str, Any]]:
    """Export every document as plain data, for the AI assistant's index.

    Returns:
        One dict per help page, course and lesson with its kind, slug, URL,
        title, summary, keywords, headings and plain text.
    """
    rows: list[dict[str, Any]] = []
    for doc in library().documents():
        row: dict[str, Any] = {
            "kind": doc.kind,
            "slug": doc.slug,
            "url": doc.url,
            "source": f"docs/{doc.path}",
            "title": doc.title,
            "summary": doc.summary,
            "keywords": list(doc.keywords),
            "headings": [title for _, title in doc.headings],
            "text": doc.text,
        }
        if isinstance(doc, HelpPage):
            row.update(section=doc.section, screens=list(doc.screens))
        if isinstance(doc, Lesson):
            row.update(course=doc.course, number=doc.number)
        rows.append(row)
    return rows
