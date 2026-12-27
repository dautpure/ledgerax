"""The platform admin console: sections, navigation tree, counts and side panels.

The platform area (``/platform/``) is the Django admin, laid out as a console
with three areas:

1. A left tree of *sections* (Support, Tenancy, Users, ...) with the models
   and tools in each, plus a row count per model.
2. The focused section: its sibling models as tabs, a few key figures for the
   open model, and the model's list.
3. A right rail with recent actions, attention queues (new sign-ups, pending
   join requests, open service requests) and quick "+ add" links.

Sections are declared in :data:`SECTIONS`. A model registered in the admin
but missing there still shows up, in a section named after its app, so a new
module is never hidden; ``test_console_sections_cover_every_admin_model``
asks for it to be placed on purpose.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Model, Q, Sum
from django.http import HttpRequest
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

COUNTS_CACHE_KEY = "platform-console-counts"
COUNTS_CACHE_SECONDS = 60
CONTEXT_ACCOUNT_KEY = "platform_context_account"


@dataclass(frozen=True)
class Tool:
    """A custom platform screen listed in a section next to the models.

    Attributes:
        label: Text in the tree.
        url_name: URL name the link points to.
        active_on: URL names that highlight this tool.
        count_of: Model label (``app.model``) whose row count is shown.
        demo_only: Hide when the demo tools are switched off.
    """

    label: str
    url_name: str
    active_on: tuple[str, ...] = ()
    count_of: str = ""
    demo_only: bool = False


@dataclass(frozen=True)
class Section:
    """A group of related models and tools in the console tree.

    Attributes:
        key: Stable identifier, used in URLs and tests.
        title: Heading in the tree and on the section page.
        description: One line under the section title.
        icon: Icon name from :data:`ledgerax.web.templatetags.ui.ICONS`.
        models: Model labels (``app_label.model_name``) in tab order.
        tools: Custom screens listed before the models.
    """

    key: str
    title: str
    description: str
    icon: str
    models: tuple[str, ...] = ()
    tools: tuple[Tool, ...] = ()


SECTIONS: tuple[Section, ...] = (
    Section(
        "support",
        "Support",
        "Find a customer, see who has which role and view the app as a user, read-only.",
        "users",
        tools=(
            Tool(
                "Customers · log in as",
                "platform_login_as",
                ("platform_login_as", "platform_account"),
                count_of="tenancy.account",
            ),
        ),
    ),
    Section(
        "tenancy",
        "Tenancy",
        "Customer accounts, their companies (legal entities) and user roles per company.",
        "building",
        models=("tenancy.account", "tenancy.company", "tenancy.membership"),
    ),
    Section(
        "users",
        "Users",
        "Everyone who can sign in, and permission groups for platform staff.",
        "users",
        models=("users.user", "auth.group"),
    ),
    Section(
        "signups",
        "Sign-ups",
        "Self sign-ups from the website and requests to join an existing customer.",
        "inbox",
        models=("signup.joinrequest", "signup.signup"),
    ),
    Section(
        "plans",
        "Pricing plans",
        "What customers can subscribe to: plans, prices, limits and features.",
        "tag",
        models=("plans.plan", "plans.feature"),
    ),
    Section(
        "billing",
        "Billing",
        "Ledgerax's monthly plan invoices to its customers: paid, due and overdue.",
        "wallet",
        models=("billing.subscriptioninvoice",),
        tools=(Tool("Create monthly invoices", "billing_run", ("billing_run",)),),
    ),
    Section(
        "modules",
        "Modules and service requests",
        "Modules switched on for one company by support, and the requests behind them.",
        "settings",
        models=("modules.servicerequest", "modules.modulegrant"),
    ),
    Section(
        "bank",
        "Bank and reconciliation",
        "Bank accounts, imported statements and their lines across all customers.",
        "bank",
        models=("bank.bankaccount", "bank.bankimport", "bank.banktransaction"),
    ),
    Section(
        "ledger",
        "General ledger",
        "Journal entries, charts of accounts, tax rates and VAT periods.",
        "book",
        models=("books.journalentry", "books.ledgeraccount", "books.taxrate", "books.vatperiod"),
    ),
    Section(
        "sales",
        "Quotes and invoices",
        "Quotes, sales invoices, recurring invoices and credit notes of every customer.",
        "document",
        models=("sales.invoice", "quotes.quote", "recurring.recurringinvoice"),
    ),
    Section(
        "purchases",
        "Bills and expenses",
        "Supplier bills and expenses of every customer.",
        "receipt",
        models=("purchases.bill", "purchases.expense"),
    ),
    Section(
        "crm",
        "Customers and suppliers",
        "The contacts that customers invoice and buy from.",
        "card",
        models=("crm.contact",),
    ),
    Section(
        "timesheets",
        "Timesheets",
        "Time entries, ready to be invoiced.",
        "clock",
        models=("timesheets.timeentry",),
    ),
    Section(
        "catalog",
        "Products and services",
        "Items with a default price, tax rate and account for invoice lines.",
        "database",
        models=("catalog.item",),
    ),
    Section(
        "audit",
        "Audit log",
        "Who changed what, across every customer and the platform.",
        "shield",
        models=("core.auditevent",),
    ),
    Section(
        "health",
        "Platform health",
        "Server errors and request times per hour, kept for 90 days.",
        "trending",
        models=("core.errorevent", "core.requeststat"),
    ),
    Section(
        "devtools",
        "Development tools",
        "Generate or delete demo customers. Switched off in production.",
        "sparkles",
        tools=(Tool("Demo data", "demo:tools", ("tools",), demo_only=True),),
    ),
)

# Quick "+ add" buttons in the right rail, in this order.
QUICK_ADD: tuple[tuple[str, str], ...] = (
    ("tenancy.account", "Customer"),
    ("tenancy.company", "Company"),
    ("tenancy.membership", "Membership"),
    ("users.user", "User"),
    ("plans.plan", "Plan"),
    ("plans.feature", "Feature"),
    ("modules.modulegrant", "Module grant"),
    ("crm.contact", "Contact"),
)


@dataclass
class NavItem:
    """One link in the tree or one tab on a section page.

    Attributes:
        label: Link text.
        url: Where it goes.
        count: Row count, or None for none.
        active: True for the page that is open.
        add_url: The model's "add" page, if the admin may add.
        model_label: ``app.model`` for models, empty for tools.
        verbose_name: Singular model name, for the "+ Add" button.
    """

    label: str
    url: str
    count: int | None = None
    active: bool = False
    add_url: str = ""
    model_label: str = ""
    verbose_name: str = ""


@dataclass
class NavSection:
    """A section as rendered: its links and whether it is the open one.

    Attributes:
        key: Section key.
        title: Section title.
        description: One-line description.
        icon: Icon name.
        items: Tools first, then models, as :class:`NavItem`.
        active: True when the open page belongs to this section.
    """

    key: str
    title: str
    description: str
    icon: str
    items: list[NavItem] = field(default_factory=list)
    active: bool = False

    @property
    def models(self) -> list[NavItem]:
        """Return only the model links (the tabs on a section page).

        Returns:
            Items that are models.
        """
        return [i for i in self.items if i.model_label]

    @property
    def active_item(self) -> NavItem | None:
        """Return the open link in this section.

        Returns:
            The active item, or None.
        """
        return next((i for i in self.items if i.active), None)

    @property
    def total(self) -> int:
        """Return the row count summed over the section's models.

        Returns:
            Sum of the model counts.
        """
        return sum(i.count or 0 for i in self.models)


def model_label(model: type[Model]) -> str:
    """Return the ``app_label.model_name`` label used in :data:`SECTIONS`.

    Args:
        model: A model class.

    Returns:
        The lower-case label.
    """
    return f"{model._meta.app_label}.{model._meta.model_name}"


def row_counts(labels: Iterable[str]) -> dict[str, int]:
    """Count the rows of each model, cached for a minute.

    The platform area runs with the RLS bypass, so these are totals across
    every customer.

    Args:
        labels: Model labels to count.

    Returns:
        Row count per label.
    """
    cached: dict[str, int] = cache.get(COUNTS_CACHE_KEY) or {}
    wanted = set(labels)
    missing = wanted - cached.keys()
    if missing:
        for label in missing:
            try:
                model = apps.get_model(label)
            except LookupError:
                continue
            cached[label] = model._default_manager.count()
        cache.set(COUNTS_CACHE_KEY, cached, COUNTS_CACHE_SECONDS)
    return {k: v for k, v in cached.items() if k in wanted}


def _open_page(request: HttpRequest, opts: Any) -> tuple[str, str]:
    """Work out which model or tool the request shows.

    Args:
        request: The current request.
        opts: The ``opts`` (model ``_meta``) in the template context, if any.

    Returns:
        ``(model label, url name)``; either may be empty.
    """
    label = f"{opts.app_label}.{opts.model_name}" if opts is not None else ""
    match = getattr(request, "resolver_match", None)
    return label, (match.url_name or "") if match else ""


def build_nav(
    request: HttpRequest, available_apps: list[dict[str, Any]], opts: Any = None
) -> list[NavSection]:
    """Build the console tree from the models the admin may see.

    Args:
        request: The current request.
        available_apps: The admin's ``available_apps`` context (permission-checked).
        opts: ``_meta`` of the model being shown, if any.

    Returns:
        Sections that have at least one visible link, in :data:`SECTIONS` order,
        followed by a section per app for models not placed in any section.
    """
    by_label: dict[str, dict[str, Any]] = {}
    app_names: dict[str, str] = {}
    for app in available_apps:
        app_names[app["app_label"]] = str(app["name"])
        for m in app["models"]:
            by_label[model_label(m["model"])] = m
    open_label, url_name = _open_page(request, opts)
    tool_counts = {t.count_of for s in SECTIONS for t in s.tools if t.count_of}
    counts = row_counts(set(by_label) | tool_counts)

    def model_item(label: str) -> NavItem:
        """Turn one admin model entry into a tree link.

        Args:
            label: The model label.

        Returns:
            The link with its count and add URL.
        """
        m = by_label[label]
        return NavItem(
            label=str(m["name"]),
            url=m.get("admin_url") or "",
            count=counts.get(label),
            active=label == open_label,
            add_url=m.get("add_url") or "",
            model_label=label,
            verbose_name=str(m["model"]._meta.verbose_name),
        )

    sections: list[NavSection] = []
    placed: set[str] = set()
    for spec in SECTIONS:
        sec = NavSection(spec.key, spec.title, spec.description, spec.icon)
        for tool in spec.tools:
            if tool.demo_only and not settings.LEDGERAX_DEMO_TOOLS_ENABLED:
                continue
            try:
                url = reverse(tool.url_name)
            except NoReverseMatch:
                continue
            sec.items.append(
                NavItem(
                    label=tool.label,
                    url=url,
                    count=counts.get(tool.count_of) if tool.count_of else None,
                    active=not open_label and url_name in tool.active_on,
                )
            )
        for label in spec.models:
            if label in by_label:
                sec.items.append(model_item(label))
                placed.add(label)
        if sec.items:
            sections.append(sec)
    leftovers: dict[str, list[str]] = {}
    for label in by_label:
        if label not in placed:
            leftovers.setdefault(label.split(".")[0], []).append(label)
    for app_label, labels in sorted(leftovers.items()):
        name = app_names.get(app_label, app_label)
        sec = NavSection(app_label, name, f"{name} records.", "database")
        sec.items = [model_item(label) for label in labels]
        sections.append(sec)
    for sec in sections:
        sec.active = any(i.active for i in sec.items)
    return sections


@dataclass
class Figure:
    """A key-figure card on a section page.

    Attributes:
        label: What is counted.
        value: The figure, already formatted.
        note: Small badge next to it, e.g. "3 demo".
        tone: Badge colour: ``neutral``, ``good``, ``warn`` or ``info``.
    """

    label: str
    value: str
    note: str = ""
    tone: str = "neutral"


def _eur(amount: Decimal) -> str:
    """Format euros the Dutch way, like the app's ``eur`` filter.

    Args:
        amount: The amount.

    Returns:
        E.g. ``€ 1.250,00``.
    """
    from ledgerax.web.templatetags.ui import eur

    return eur(amount)


def _account_figures() -> list[Figure]:
    """Key figures for customer accounts.

    Returns:
        Accounts, monthly plan revenue and users.
    """
    from ledgerax.tenancy.models import Account, AccountUser

    accounts = Account.objects.aggregate(
        total=Count("pk"),
        demo=Count("pk", filter=Q(is_demo=True)),
        alerts=Count("pk", filter=~Q(plan_alert="")),
    )
    revenue = Account.objects.filter(is_demo=False).aggregate(s=Sum("plan__monthly_price"))["s"]
    paying = Account.objects.filter(is_demo=False, plan__monthly_price__gt=0).count()
    users = AccountUser.objects.values("user").distinct().count()
    avg = f"{users / accounts['total']:.1f}".replace(".", ",") if accounts["total"] else "0"
    return [
        Figure("Customer accounts", str(accounts["total"]), f"{accounts['demo']} demo", "info"),
        Figure(
            "Monthly plan revenue (excl. demo)",
            _eur(revenue or Decimal(0)),
            f"{paying} paying",
            "good",
        ),
        Figure("Users in accounts", str(users), f"{avg} per account"),
        Figure(
            "Near a plan limit",
            str(accounts["alerts"]),
            "alert sent" if accounts["alerts"] else "none",
            "warn" if accounts["alerts"] else "good",
        ),
    ]


def _billing_figures() -> list[Figure]:
    """Key figures for customer invoices: received, due, overdue, this month.

    Returns:
        Four cards, amounts incl. VAT.
    """
    from ledgerax.billing.services import receivables

    r = receivables()
    return [
        Figure("Received · 30 days", _eur(r.received_30d), f"{r.received_count} paid", "good"),
        Figure("Due", _eur(r.due), f"{r.due_count} open", "info"),
        Figure(
            "Overdue",
            _eur(r.overdue),
            f"{r.overdue_count} late",
            "bad" if r.overdue_count else "neutral",
        ),
        Figure("Invoiced this month", _eur(r.invoiced_month)),
    ]


def _status_figures(model: type[Model], field_name: str, label: str) -> list[Figure]:
    """Key figures for a model with a status field: one card per status.

    Args:
        model: The model.
        field_name: The choices field holding the status.
        label: Plural noun for the total card.

    Returns:
        A total card plus one card per status that has rows.
    """
    f = model._meta.get_field(field_name)
    rows = dict(
        model._default_manager.values_list(field_name)
        .annotate(n=Count("pk"))
        .values_list(field_name, "n")
    )
    names = dict(getattr(f, "choices", None) or [])
    figures = [Figure(label, str(sum(rows.values())))]
    for value, name in names.items():
        n = rows.get(value, 0)
        tone = "warn" if value in {"open", "pending", "pending_email"} and n else "neutral"
        figures.append(Figure(str(name), str(n), tone=tone))
    return figures[:4]


def _generic_figures(model: type[Model]) -> list[Figure]:
    """Key figures for any model: total, demo share and recent additions.

    Args:
        model: The model.

    Returns:
        Up to three cards.
    """
    qs = model._default_manager.all()
    total = qs.count()
    figures = [Figure(f"Total {model._meta.verbose_name_plural}", str(total))]
    names = {f.name for f in model._meta.get_fields()}
    demo_filter: Q | None = None
    if "is_demo" in names:
        demo_filter = Q(is_demo=True)
    elif "account" in names:
        demo_filter = Q(account__is_demo=True)
    if demo_filter is not None:
        demo = qs.filter(demo_filter).count()
        figures.append(Figure("In demo accounts", str(demo), f"{total - demo} real", "info"))
    since = timezone.now() - dt.timedelta(days=30)
    stamps = [
        f.name
        for f in model._meta.concrete_fields
        if f.name in {"created_at", "date_joined", "granted_at", "imported_at", "at"}
        and f.get_internal_type() == "DateTimeField"
    ]
    if stamps:
        recent = qs.filter(**{f"{stamps[0]}__gte": since}).count()
        figures.append(Figure("Added in the last 30 days", str(recent), tone="good"))
    return figures


def _special_figures() -> dict[str, Callable[[], list[Figure]]]:
    """Return the models that have their own key figures.

    Returns:
        Builder per model label.
    """
    from ledgerax.modules.models import ServiceRequest
    from ledgerax.signup.models import JoinRequest, Signup

    return {
        "billing.subscriptioninvoice": _billing_figures,
        "tenancy.account": _account_figures,
        "signup.signup": lambda: _status_figures(Signup, "status", "Sign-ups"),
        "signup.joinrequest": lambda: _status_figures(JoinRequest, "status", "Join requests"),
        "modules.servicerequest": lambda: _status_figures(
            ServiceRequest, "status", "Service requests"
        ),
    }


def key_figures(model: type[Model]) -> list[Figure]:
    """Return the key-figure cards for a model's section page.

    Args:
        model: The model whose list is open.

    Returns:
        Up to four cards.
    """
    builder = _special_figures().get(model_label(model))
    return builder() if builder else _generic_figures(model)


@dataclass
class Queue:
    """Something waiting for the platform admin, in the right rail.

    Attributes:
        label: What waits.
        url: The filtered list.
        count: How many.
        note: Badge text, e.g. "3 new".
        tone: Badge colour.
    """

    label: str
    url: str
    count: int
    note: str
    tone: str


def attention_queues() -> list[Queue]:
    """Return what needs a look: sign-ups, join requests, service requests, late invoices.

    Returns:
        The queues, with links to their filtered lists.
    """
    from ledgerax.billing.models import SubscriptionInvoice
    from ledgerax.modules.models import ServiceRequest
    from ledgerax.signup.models import JoinRequest, Signup

    week = timezone.now() - dt.timedelta(days=7)
    new_signups = Signup.objects.filter(created_at__gte=week).count()
    pending = JoinRequest.objects.filter(status=JoinRequest.Status.PENDING).count()
    open_requests = ServiceRequest.objects.filter(status=ServiceRequest.Status.OPEN).count()
    overdue = SubscriptionInvoice.objects.filter(
        status=SubscriptionInvoice.Status.OPEN, due_on__lt=timezone.localdate()
    ).count()
    return [
        Queue(
            "Sign-ups this week",
            reverse("admin:signup_signup_changelist"),
            new_signups,
            f"{new_signups} new",
            "good" if new_signups else "neutral",
        ),
        Queue(
            "Join requests",
            reverse("admin:signup_joinrequest_changelist") + "?status__exact=pending",
            pending,
            f"{pending} pending",
            "warn" if pending else "neutral",
        ),
        Queue(
            "Service requests",
            reverse("admin:modules_servicerequest_changelist") + "?status__exact=open",
            open_requests,
            f"{open_requests} open",
            "info" if open_requests else "neutral",
        ),
        Queue(
            "Overdue customer invoices",
            reverse("admin:billing_subscriptioninvoice_changelist") + "?status__exact=open",
            overdue,
            f"{overdue} overdue",
            "bad" if overdue else "neutral",
        ),
    ]


def quick_add(sections: list[NavSection]) -> list[tuple[str, str]]:
    """Return the quick "+ add" links the admin may use.

    Args:
        sections: The built tree (carries each model's add URL).

    Returns:
        ``(label, url)`` pairs in :data:`QUICK_ADD` order.
    """
    adds = {i.model_label: i.add_url for s in sections for i in s.models if i.add_url}
    return [(label, adds[key]) for key, label in QUICK_ADD if key in adds]
