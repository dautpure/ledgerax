"""The help and academy Markdown is complete, consistent and searchable.

These tests guard the writing rules: every help page explains the business
process before the steps, every "Help" button points at a real screen, every
link works inside the app, and MkDocs lists every file.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import URLPattern, URLResolver, get_resolver

from ledgerax.helpcenter.content import SECTIONS, load, render, split_front_matter, url_for_path

DOCS = Path(settings.BASE_DIR) / "docs"


@pytest.fixture(scope="module")
def lib():
    """The library, loaded once for the module."""
    return load(DOCS)


def _url_names(resolver: URLResolver, prefix: str = "") -> set[str]:
    """Collect every namespaced URL name of the project.

    Args:
        resolver: The resolver to walk.
        prefix: Namespace prefix so far.

    Returns:
        Names like ``sales:invoices``.
    """
    names: set[str] = set()
    for pattern in resolver.url_patterns:
        if isinstance(pattern, URLResolver):
            ns = f"{prefix}{pattern.namespace}:" if pattern.namespace else prefix
            names |= _url_names(pattern, ns)
        elif isinstance(pattern, URLPattern) and pattern.name:
            names.add(prefix + pattern.name)
    return names


def test_every_help_page_has_a_known_section_and_summary(lib):
    """Sections drive the help center home; summaries show in lists and search."""
    assert len(lib.pages) >= 38
    for page in lib.pages.values():
        assert page.section in SECTIONS, page.slug
        assert page.summary, page.slug


def test_help_pages_explain_the_process_before_the_steps(lib):
    """Each page starts with what it is for, then how to do it in Ledgerax."""
    for page in lib.pages.values():
        titles = [title for _, title in page.headings]
        assert titles[0] == "What it is for", page.slug
        assert any(t.startswith("How to") for t in titles), page.slug


def test_screens_are_real_url_names_and_unique(lib):
    """Every contextual Help button points at a screen that exists, once."""
    names = _url_names(get_resolver())
    seen: dict[str, str] = {}
    for page in lib.pages.values():
        for screen in page.screens:
            assert screen in names, f"{page.slug}: unknown screen {screen}"
            assert screen not in seen, f"{screen} in {seen.get(screen)} and {page.slug}"
            seen[screen] = page.slug


def test_main_module_screens_have_help(lib):
    """Every sidebar module opens its own help page from the Help button."""
    from ledgerax.web.navigation import NAVIGATION

    for section in NAVIGATION:
        for item in section.items:
            if item.url_name and not item.url_name.startswith("help:"):
                assert item.url_name in lib.screens, item.url_name


def test_no_broken_links(lib):
    """Relative links resolve to a help page, course or lesson that exists."""
    known = {d.url for d in lib.documents()}
    for doc in lib.documents():
        _, body = split_front_matter((DOCS / doc.path).read_text(encoding="utf-8"))
        html, _, broken = render(body, doc.path)
        assert not broken, f"{doc.path}: {broken}"
        for href in re.findall(r'href="(/(?:help|academy)/[^"#]*)', html):
            assert href in known, f"{doc.path}: {href}"


def test_courses_have_lessons_and_known_help_pages(lib):
    """Every course has a few short lessons, each with a self-check."""
    assert len(lib.courses) >= 10
    for course in lib.courses:
        assert 3 <= len(course.lessons) <= 6, course.slug
        assert set(course.help_pages) <= set(lib.pages), course.slug
        for lesson in course.lessons:
            assert lesson.summary and lesson.minutes <= 10, lesson.path
            if lesson.number == 1 or "Check yourself" in [t for _, t in lesson.headings]:
                continue
            pytest.fail(f"{lesson.path} has no 'Check yourself' section")


def test_mkdocs_lists_every_help_and_academy_file():
    """The documentation site shows the same pages as the app."""
    config = (Path(settings.BASE_DIR) / "mkdocs.yml").read_text(encoding="utf-8")
    files = [p.relative_to(DOCS).as_posix() for p in DOCS.glob("help/*.md")]
    files += [p.relative_to(DOCS).as_posix() for p in DOCS.glob("academy/*/*.md")]
    for path in files:
        assert f": {path}" in config, f"{path} missing from mkdocs.yml nav"


def test_url_for_path():
    """Docs paths map to in-app URLs; other docs stay MkDocs-only."""
    assert url_for_path("help/bank.md") == "/help/bank/"
    assert url_for_path("academy/vat/index.md") == "/academy/vat/"
    assert url_for_path("academy/vat/01-how-vat-works.md") == "/academy/vat/01-how-vat-works/"
    assert url_for_path("operations/aws-setup.md") is None


def test_search_finds_dutch_terms_and_ranks_titles_first(lib):
    """Dutch keywords work, all words must match, and snippets are escaped."""
    assert lib.search("factuur")[0].document.slug == "invoices"
    assert lib.search("btw-aangifte")[0].document.slug == "vat-returns"
    assert lib.search("jaaropgave")[0].document.slug == "jaaropgave"
    assert lib.search("x") == []
    assert lib.search("credit note zzzz-nothing") == []
    hit = lib.search("<script>credit")
    assert all("<script>" not in h.snippet for h in hit)
    snippet = lib.search("management fee")[0].snippet
    assert "<mark>" in snippet


def test_corpus_rows_for_the_ai_assistant(lib, settings):
    """The export has every document with plain text and its source file."""
    from ledgerax.helpcenter.content import corpus

    rows = corpus()
    assert len(rows) == len(lib.documents())
    invoice = next(r for r in rows if r["kind"] == "help" and r["slug"] == "invoices")
    assert invoice["source"] == "docs/help/invoices.md"
    assert "sales:invoices" in invoice["screens"]
    assert "gap-free" in invoice["text"]
