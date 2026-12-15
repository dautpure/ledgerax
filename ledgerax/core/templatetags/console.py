"""Template tags for the platform admin console (see :mod:`ledgerax.core.console`)."""

from __future__ import annotations

from typing import Any

from django import template
from django.db.models import Model

from ledgerax.core import console

register = template.Library()


@register.simple_tag(takes_context=True)
def console_nav(context: template.Context) -> list[console.NavSection]:
    """Build the console tree once per page and keep it on the context.

    Args:
        context: The admin template context (needs ``request`` and ``available_apps``).

    Returns:
        The sections, with the open page marked.
    """
    root = context.dicts[0]
    if "_console_nav" not in root:
        request = context.get("request")
        apps = context.get("available_apps") or []
        root["_console_nav"] = (
            console.build_nav(request, apps, context.get("opts")) if request else []
        )
    return root["_console_nav"]


@register.simple_tag(takes_context=True)
def console_totals(context: template.Context) -> dict[str, int]:
    """Count the sections and models in the tree, for the filter box.

    Args:
        context: The template context.

    Returns:
        ``sections`` and ``models``.
    """
    nav = console_nav(context)
    return {"sections": len(nav), "models": sum(len(s.models) for s in nav)}


@register.simple_tag(takes_context=True)
def console_section(context: template.Context) -> console.NavSection | None:
    """Return the section that the open page belongs to.

    Args:
        context: The template context.

    Returns:
        The active section, or None on pages outside the tree.
    """
    return next((s for s in console_nav(context) if s.active), None)


@register.simple_tag(takes_context=True)
def console_quick_add(context: template.Context) -> list[tuple[str, str]]:
    """Return the quick "+ add" links for the right rail.

    Args:
        context: The template context.

    Returns:
        ``(label, url)`` pairs.
    """
    return console.quick_add(console_nav(context))


@register.simple_tag
def console_queues() -> list[console.Queue]:
    """Return the attention queues for the right rail.

    Returns:
        New sign-ups, pending join requests and open service requests.
    """
    return console.attention_queues()


@register.simple_tag
def console_figures(opts: Any) -> list[console.Figure]:
    """Return the key-figure cards for a model's list.

    Args:
        opts: The model's ``_meta``.

    Returns:
        Up to four cards; none without a model.
    """
    model: type[Model] | None = getattr(opts, "model", None)
    return console.key_figures(model) if model is not None else []


@register.simple_tag(takes_context=True)
def console_support(context: template.Context) -> dict[str, Any]:
    """Return what the "Log in as customer" bar needs.

    The chosen customer is kept in the session (see
    :func:`ledgerax.tenancy.views.platform_context`), so it stays picked while
    the platform admin moves between sections.

    Args:
        context: The template context.

    Returns:
        ``accounts`` (id, name), ``account`` (the chosen one or None) and
        ``users`` (account links of that customer, admins first).
    """
    from ledgerax.tenancy.models import Account, AccountUser

    request = context.get("request")
    chosen = request.session.get(console.CONTEXT_ACCOUNT_KEY) if request else None
    accounts = list(Account.objects.order_by("name").values_list("pk", "name"))
    account = next((a for a in accounts if a[0] == chosen), None)
    users: list[AccountUser] = []
    if account:
        users = list(
            AccountUser.objects.filter(account_id=account[0])
            .select_related("user")
            .order_by("-is_admin", "user__email")
        )
    return {"accounts": accounts, "account": account, "users": users}


@register.filter
def tone_class(tone: str) -> str:
    """Map a tone to its badge class.

    Args:
        tone: ``neutral``, ``good``, ``warn`` or ``info``.

    Returns:
        The CSS class.
    """
    return f"lx-badge lx-badge-{tone or 'neutral'}"


@register.simple_tag
def platform_overview(period: str | None = None) -> Any:
    """Collect the figures for the platform overview page.

    Args:
        period: The picker value (``24h``, ``7d`` or ``30d``).

    Returns:
        A :class:`ledgerax.core.dashboard.Overview`.
    """
    from ledgerax.core.dashboard import overview

    return overview(period)


@register.simple_tag
def sparkline_points(values: list) -> str:
    """Return SVG polyline points for a sparkline.

    Args:
        values: The series, oldest first.

    Returns:
        The ``points`` attribute value.
    """
    from ledgerax.core.dashboard import sparkline

    return sparkline(values)


@register.filter
def pluck(items: list, attr: str) -> list:
    """Return one attribute of every item.

    Args:
        items: Objects.
        attr: Attribute name.

    Returns:
        The attribute values, in order.
    """
    return [getattr(i, attr) for i in items]
