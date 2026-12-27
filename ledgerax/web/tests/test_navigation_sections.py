"""The sidebar keeps day-to-day bookkeeping apart from periodic accounting work."""

from ledgerax.web.navigation import NAVIGATION


def _section(title: str) -> list[str]:
    """Return the item labels of a sidebar section.

    Args:
        title: Section heading.

    Returns:
        The labels in display order.
    """
    return [item.label for s in NAVIGATION if s.title == title for item in s.items]


def test_sidebar_sections_in_order():
    """Bookkeeping comes before Accounting, and the old Year-end group is gone."""
    titles = [s.title for s in NAVIGATION]
    assert titles.index("Bookkeeping") < titles.index("Accounting")
    assert "Year-end" not in titles


def test_bookkeeping_and_accounting_items():
    """Recording screens sit under Bookkeeping, returns and closing under Accounting."""
    assert _section("Bookkeeping") == [
        "Bank & reconciliation",
        "General ledger",
        "Chart of accounts",
        "Fixed assets",
        "Private account",
        "Documents",
    ]
    assert _section("Accounting") == [
        "Compliance calendar",
        "VAT returns",
        "VAT & KOR",
        "Year-end & accounts",
        "Corporate tax (Vpb)",
        "Income tax (IB)",
        "Dividends",
        "Property & vehicles",
        "Move to a BV",
    ]


def test_every_slug_is_listed_once():
    """Moving items between sections never duplicates a link."""
    slugs = [item.slug for s in NAVIGATION for item in s.items]
    assert len(slugs) == len(set(slugs))
