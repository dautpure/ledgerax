"""Sidebar navigation for the app shell.

Sections follow the Gemini design brief. Modules that are not built yet point
to a "coming soon" page that names the roadmap phase delivering them.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NavItem:
    """One sidebar link.

    Attributes:
        label: Text shown in the sidebar.
        slug: Module identifier, used in the coming-soon URL.
        icon: Name of the inline SVG icon (see ``templates/web/_icon.html``).
        phase: Roadmap phase that delivers the module; 0 means available now.
    """

    label: str
    slug: str
    icon: str
    phase: int = 0


@dataclass(frozen=True)
class NavSection:
    """A titled group of sidebar links.

    Attributes:
        title: Section heading.
        items: Links in display order.
    """

    title: str
    items: tuple[NavItem, ...]


NAVIGATION: tuple[NavSection, ...] = (
    NavSection(
        "Overview",
        (
            NavItem("Dashboard", "dashboard", "home"),
            NavItem("Compliance calendar", "compliance", "calendar", 4),
        ),
    ),
    NavSection(
        "Sales",
        (
            NavItem("Customers", "customers", "users", 2),
            NavItem("Invoices", "invoices", "document", 2),
            NavItem("Credit notes", "credit-notes", "receipt", 2),
        ),
    ),
    NavSection(
        "Purchases",
        (
            NavItem("Bills", "bills", "inbox", 2),
            NavItem("Expenses", "expenses", "card", 2),
        ),
    ),
    NavSection(
        "Accounting",
        (
            NavItem("Bank & reconciliation", "bank", "bank", 3),
            NavItem("VAT returns", "vat", "percent", 3),
            NavItem("General ledger", "ledger", "book", 2),
        ),
    ),
    NavSection(
        "Team",
        (
            NavItem("Timesheets", "timesheets", "clock", 2),
            NavItem("Payroll", "payroll", "wallet", 5),
        ),
    ),
    NavSection(
        "Settings",
        (NavItem("Activity log", "activity", "shield"),),
    ),
)


def find_item(slug: str) -> NavItem | None:
    """Look up a navigation item by its slug.

    Args:
        slug: Module identifier.

    Returns:
        The matching item, or None.
    """
    for section in NAVIGATION:
        for item in section.items:
            if item.slug == slug:
                return item
    return None
