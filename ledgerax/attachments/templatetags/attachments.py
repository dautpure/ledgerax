"""The attachments card shown on every record that keeps proof."""

from __future__ import annotations

from typing import Any

from django import template
from django.db.models import Model

from ledgerax.attachments import services
from ledgerax.attachments.folders import folder_choices
from ledgerax.attachments.registry import target_for

register = template.Library()


@register.inclusion_tag("attachments/_card.html", takes_context=True)
def attachments_card(context: template.Context, obj: Model | None) -> dict[str, Any]:
    """Render the attachments card for a record.

    Usage: ``{% load attachments %}{% attachments_card bill %}``.

    Args:
        context: The page context (needs ``request`` and ``can_write``).
        obj: The record; nothing is shown for None or an unsaved record.

    Returns:
        Context for ``attachments/_card.html``.
    """
    request = context.get("request")
    target = target_for(obj) if obj is not None and obj.pk else None
    if target is None or request is None or obj is None:
        return {"show": False}
    tenant = getattr(request, "tenant", None)
    if target.payroll and not (tenant and tenant.sees_payroll):
        return {"show": False}
    can_write = bool(context.get("can_write"))
    company = getattr(request, "company", None) or getattr(tenant, "company", None)
    owns = company is not None and company.pk == target.owner(obj)
    return {
        "owns": owns,
        "folders": folder_choices(company) if company is not None and owns and can_write else [],
        "show": True,
        "obj": obj,
        "target": target,
        "kind": target.kind(obj),
        "label": target.label,
        "rows": services.rows(obj, can_write=can_write),
        "can_write": can_write,
        "accept": services.ACCEPT,
        "max_mb": services.MAX_BYTES // (1024 * 1024),
        "next": request.get_full_path(),
        "csrf_token": context.get("csrf_token"),
    }
