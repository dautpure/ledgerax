"""Sidebar navigation for the app shell.

Sections follow the Gemini design brief. *Bookkeeping* holds the day-to-day
recording (bank, ledger, accounts, proof files); *Accounting* holds the
periodic and compliance work (calendar, VAT returns, year-end, Vpb, dividends,
property and road tax). Built modules link to their URL name;
modules that are not built yet point to a "coming soon" page that names the
roadmap phase delivering them.
"""

from __future__ import annotations

from dataclasses import dataclass

from ledgerax.modules.rules import CompanyModules


@dataclass(frozen=True)
class NavItem:
    """One sidebar link.

    Attributes:
        label: Text shown in the sidebar.
        slug: Module identifier, used in the coming-soon URL.
        icon: Name of the inline SVG icon (see ``templates/web/_icon.html``).
        phase: Roadmap phase that delivers the module; 0 means available now.
        url_name: Django URL name of the module's main screen; empty for
            modules that are not built yet.
        admin_only: Shown only to customer admins.
        payroll_only: Shown only to users who may see salaries (owners,
            accountants and customer admins).
        module: Module that must be on for the active company (see
            :mod:`ledgerax.modules.rules`); empty for screens every company has.
    """

    label: str
    slug: str
    icon: str
    phase: int = 0
    url_name: str = ""
    admin_only: bool = False
    payroll_only: bool = False
    module: str = ""


@dataclass(frozen=True)
class NavSection:
    """A titled group of sidebar links.

    Attributes:
        title: Section heading.
        items: Links in display order.
        payroll_only: The whole section is shown only to users who may see
            salaries (owners, accountants and customer admins).
    """

    title: str
    items: tuple[NavItem, ...]
    payroll_only: bool = False


NAVIGATION: tuple[NavSection, ...] = (
    NavSection(
        "Overview",
        (
            NavItem("Dashboard", "dashboard", "home", url_name="web:dashboard"),
            NavItem("Processes", "processes", "list", url_name="processes:index"),
            NavItem("Group structure", "group", "network", url_name="web:group", module="group"),
        ),
    ),
    NavSection(
        "Sales",
        (
            NavItem("Customers", "customers", "users", url_name="crm:customers", module="sales"),
            NavItem(
                "Products & services", "items", "tag", url_name="catalog:items", module="sales"
            ),
            NavItem("Quotes", "quotes", "pencil", url_name="quotes:list", module="sales"),
            NavItem("Invoices", "invoices", "document", url_name="sales:invoices", module="sales"),
            NavItem(
                "Recurring invoices",
                "recurring",
                "repeat",
                url_name="recurring:list",
                module="sales",
            ),
            NavItem(
                "Credit notes",
                "credit-notes",
                "receipt",
                url_name="sales:credit_notes",
                module="sales",
            ),
        ),
    ),
    NavSection(
        "Purchases",
        (
            NavItem("Receipt inbox", "receipts", "receipt", url_name="receipts:inbox"),
            NavItem("Suppliers", "suppliers", "building", url_name="crm:suppliers"),
            NavItem("Bills", "bills", "inbox", url_name="purchases:bills"),
            NavItem("Expenses", "expenses", "card", url_name="purchases:expenses"),
        ),
    ),
    NavSection(
        "Bookkeeping",
        (
            NavItem("Bank & reconciliation", "bank", "bank", url_name="bank:transactions"),
            NavItem("General ledger", "ledger", "book", url_name="books:journal"),
            NavItem("Chart of accounts", "accounts", "database", url_name="books:accounts"),
            NavItem("Fixed assets", "fixed-assets", "building", url_name="fixedassets:index"),
            NavItem(
                "Private account",
                "private",
                "wallet",
                url_name="owner:private",
                module="income_tax",
            ),
            NavItem("Documents", "documents", "paperclip", url_name="attachments:archive"),
        ),
    ),
    NavSection(
        "Accounting",
        (
            NavItem(
                "Compliance calendar", "compliance", "calendar", url_name="compliance:calendar"
            ),
            NavItem("VAT returns", "vat", "percent", url_name="books:vat_returns", module="vat"),
            NavItem("VAT & KOR", "kor", "percent", url_name="vatschemes:kor", module="kor"),
            NavItem(
                "Year-end & accounts", "year-end", "lock", url_name="books:years", module="year_end"
            ),
            NavItem(
                "Corporate tax (Vpb)", "vpb", "trending", url_name="corporate:vpb", module="vpb"
            ),
            NavItem(
                "Income tax (IB)",
                "income-tax",
                "trending",
                url_name="owner:income_tax",
                module="income_tax",
            ),
            NavItem(
                "Dividends",
                "dividends",
                "wallet",
                url_name="corporate:dividends",
                module="dividends",
            ),
            NavItem(
                "Property & vehicles",
                "property-vehicles",
                "car",
                url_name="assettax:index",
                module="property",
            ),
            NavItem(
                "Move to a BV",
                "bv-conversion",
                "bv",
                url_name="owner:conversion",
                module="bv_conversion",
            ),
        ),
    ),
    NavSection(
        "Team",
        (
            NavItem(
                "Timesheets", "timesheets", "clock", url_name="timesheets:list", module="timesheets"
            ),
            NavItem("Mileage log", "mileage", "car", url_name="mileage:log"),
            NavItem(
                "Hours criterion", "hours", "clock", url_name="owner:hours", module="income_tax"
            ),
        ),
    ),
    NavSection(
        "Payroll",
        (
            NavItem(
                "Employees",
                "employees",
                "users",
                url_name="payroll:employees",
                payroll_only=True,
                module="payroll",
            ),
            NavItem(
                "Pay runs",
                "payroll",
                "wallet",
                url_name="payroll:index",
                payroll_only=True,
                module="payroll",
            ),
            NavItem(
                "Payslips & wage tax",
                "payslips",
                "receipt",
                url_name="payroll:payslip_list",
                payroll_only=True,
                module="payroll",
            ),
            NavItem(
                "Jaaropgaven",
                "jaaropgave",
                "document",
                url_name="payroll:jaaropgaven_current",
                payroll_only=True,
                module="payroll",
            ),
            NavItem(
                "Customary salary",
                "salary-check",
                "trending",
                url_name="payroll:salary_checks_current",
                payroll_only=True,
                module="customary_salary",
            ),
            NavItem(
                "WKR budget",
                "wkr",
                "percent",
                url_name="payroll:wkr_current",
                payroll_only=True,
                module="payroll",
            ),
            NavItem(
                "Management fee",
                "management-fee",
                "network",
                url_name="payroll:agreements",
                payroll_only=True,
                module="management_fee",
            ),
            NavItem(
                "Payroll documents",
                "payroll-documents",
                "paperclip",
                url_name="payroll:documents",
                payroll_only=True,
                module="payroll",
            ),
            NavItem(
                "Payroll settings",
                "payroll-settings",
                "settings",
                url_name="payroll:settings",
                payroll_only=True,
                module="payroll",
            ),
        ),
        payroll_only=True,
    ),
    NavSection(
        "Settings",
        (
            NavItem("Companies", "companies", "building", url_name="web:companies"),
            NavItem("Company details", "company", "settings", url_name="web:company"),
            NavItem(
                "Invoice design",
                "invoice-settings",
                "document",
                url_name="sales:settings",
                module="sales",
            ),
            NavItem("Users & access", "users", "users", url_name="web:users", admin_only=True),
            NavItem("Plan", "plan", "sparkles", url_name="web:plan", admin_only=True),
            NavItem("Tax rates", "tax-rates", "percent", url_name="books:tax_rates"),
            NavItem("Activity log", "activity", "shield", url_name="web:activity"),
        ),
    ),
    NavSection(
        "Help",
        (
            NavItem("Help center", "help", "help", url_name="help:index"),
            NavItem("Service requests", "support", "chat", url_name="modules:requests"),
            NavItem("Academy", "academy", "academy", url_name="help:academy"),
        ),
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


def navigation_for(modules: CompanyModules) -> tuple[NavSection, ...]:
    """The sidebar for one company: items whose module is off are left out.

    A section with nothing left is dropped. Role checks (customer admin,
    payroll) still happen in the template.

    Args:
        modules: What the active company sees (see :func:`ledgerax.modules.rules.modules_for`).

    Returns:
        The sections to show.
    """
    out = []
    for section in NAVIGATION:
        items = tuple(i for i in section.items if modules.has(i.module))
        if items:
            out.append(NavSection(section.title, items, section.payroll_only))
    return tuple(out)
