"""Screens and actions for attachments: upload, open, remove, and the documents archive."""

from __future__ import annotations

from typing import Any

from django.apps import apps
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Model, Q
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ledgerax.attachments import services
from ledgerax.attachments.models import Attachment
from ledgerax.attachments.registry import TARGETS, Target, target_for
from ledgerax.web.access import company_view, shell


def may_open(request: HttpRequest, target: Target, obj: Model) -> bool:
    """Whether the user may see a record's attachments in the active company.

    Args:
        request: The current request (``request.company`` set).
        target: The record's rules.
        obj: The record.

    Returns:
        True when the record belongs to (or is shared with) the active
        company, and payroll records only for users who may see salaries.
    """
    if request.company.pk not in target.companies(obj):  # type: ignore[attr-defined]
        return False
    return not target.payroll or request.tenant.sees_payroll  # type: ignore[attr-defined]


def _record(request: HttpRequest, label: str, pk: int) -> tuple[Target, Model]:
    """Load a record the user may attach files to.

    Args:
        request: The current request.
        label: ``app_label.modelname``.
        pk: Record id.

    Returns:
        The rules and the record.

    Raises:
        Http404: Unknown type, a record of another tenant or company, or no access.
    """
    target = TARGETS.get(label)
    if target is None:
        raise Http404("Unknown record type")
    model = apps.get_model(label)
    obj = get_object_or_404(model, pk=pk)  # RLS hides other tenants' rows
    if not may_open(request, target, obj):
        raise Http404("No access")
    return target, obj


def _attachment(request: HttpRequest, pk: int) -> Attachment:
    """Load an attachment the user may open.

    Args:
        request: The current request.
        pk: Attachment id.

    Returns:
        The attachment.

    Raises:
        Http404: Another tenant's or company's file, or a payroll file for a
            user who may not see salaries.
    """
    att = get_object_or_404(Attachment.objects.select_related("content_type"), pk=pk)
    obj = att.target
    target = target_for(obj) if obj is not None else None
    if target is None or obj is None:
        if att.company_id != request.company.pk:  # type: ignore[attr-defined]
            raise Http404("No access")
        return att
    if not may_open(request, target, obj):
        raise Http404("No access")
    return att


def _back(request: HttpRequest, fallback: str) -> HttpResponse:
    """Redirect to the ``next`` page if it is on this site, else to ``fallback``.

    Args:
        request: The current request.
        fallback: URL to use when ``next`` is missing or foreign.

    Returns:
        The redirect.
    """
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return redirect(nxt)
    return redirect(fallback)


@company_view("documents")
@require_POST
def upload(request: HttpRequest, label: str, pk: int) -> HttpResponse:
    """Attach one or more files to a record.

    Args:
        request: POST with ``files`` (several allowed), optional ``note`` and ``next``.
        label: ``app_label.modelname`` of the record.
        pk: Record id.

    Returns:
        A redirect back to the record.
    """
    target, obj = _record(request, label, pk)
    files = request.FILES.getlist("files")
    if not files:
        messages.error(request, "Choose a file to attach.")
        return _back(request, target.url(obj))
    try:
        added = services.add(obj, files, request.user, request.POST.get("note", ""))
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
    else:
        names = ", ".join(a.name for a in added)
        messages.success(request, f"Attached: {names}.")
    return _back(request, target.url(obj))


@company_view("documents")
@require_POST
def remove(request: HttpRequest, pk: int) -> HttpResponse:
    """Remove an attachment from its record (the file is kept).

    Args:
        request: POST with optional ``next``.
        pk: Attachment id.

    Returns:
        A redirect back to the record or the archive.
    """
    att = _attachment(request, pk)
    obj = att.target
    target = target_for(obj) if obj is not None else None
    fallback = target.url(obj) if target and obj is not None else "attachments:archive"
    try:
        services.remove(att, request.user)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"{att.name} removed. The file stays in the archive.")
    return _back(request, fallback)


@company_view("documents")
def download(request: HttpRequest, pk: int) -> HttpResponse:
    """Open or download an attachment.

    PDFs and common images open in the browser; other types are downloaded.

    Args:
        request: GET, ``?download=1`` forces a download.
        pk: Attachment id.

    Returns:
        The file.
    """
    att = _attachment(request, pk)
    inline = att.mime_type in services.INLINE_TYPES and not request.GET.get("download")
    response = FileResponse(
        att.file.open("rb"),
        as_attachment=not inline,
        filename=att.name,
        content_type=att.mime_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response  # type: ignore[return-value]


def _visible_labels(request: HttpRequest) -> list[str]:
    """Record types whose attachments the user may list.

    Args:
        request: The current request.

    Returns:
        Labels, without payroll types for users who may not see salaries.
    """
    sees_payroll = request.tenant.sees_payroll  # type: ignore[attr-defined]
    return [t.label for t in TARGETS.values() if sees_payroll or not t.payroll]


@company_view("documents")
def archive(request: HttpRequest) -> HttpResponse:
    """Every file attached to any record of the active company.

    Args:
        request: GET with optional ``type`` (record type), ``q`` (file name or
            note), ``removed=1`` (also removed files) and ``page``.

    Returns:
        The archive page.
    """
    company = request.company  # type: ignore[attr-defined]
    labels = _visible_labels(request)
    qs = Attachment.objects.filter(company=company).select_related(
        "content_type", "uploaded_by", "removed_by"
    )
    allowed = Q()
    for label in labels:
        app_label, model = label.split(".")
        allowed |= Q(content_type__app_label=app_label, content_type__model=model)
    qs = qs.filter(allowed)
    kind = request.GET.get("type", "")
    if kind in labels:
        app_label, model = kind.split(".")
        qs = qs.filter(content_type__app_label=app_label, content_type__model=model)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(note__icontains=q))
    show_removed = request.GET.get("removed") == "1"
    if not show_removed:
        qs = qs.filter(removed_at__isnull=True)
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    items: list[dict[str, Any]] = []
    for att in page.object_list:
        obj = att.target
        target = target_for(obj) if obj is not None else None
        items.append(
            {
                "a": att,
                "record": obj,
                "kind": target.title if target else att.content_type.name.capitalize(),
                "url": target.url(obj) if target and obj is not None else "",
            }
        )
    context = {
        "items": items,
        "page": page,
        "types": [(label, TARGETS[label].title) for label in labels],
        "kind": kind,
        "q": q,
        "show_removed": show_removed,
        "total": qs.count(),
    }
    return shell(request, "attachments/archive.html", context, "documents")
