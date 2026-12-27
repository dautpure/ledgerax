"""Screens and actions for attachments: upload, open, remove, and the documents archive."""

from __future__ import annotations

from typing import Any

from django.apps import apps
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Model, Q, QuerySet
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from ledgerax.attachments import folders, services
from ledgerax.attachments.models import Attachment, AttachmentComment, Folder
from ledgerax.attachments.registry import TARGETS, Target, target_for
from ledgerax.books.models import FiscalYear
from ledgerax.books.year_end import fiscal_years
from ledgerax.crm.models import Contact
from ledgerax.readiness.accountant_pack import may_download
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.web.access import company_view, may_write_in, shell


def may_open(request: HttpRequest, target: Target, obj: Model) -> bool:
    """Whether the user may see a record's attachments in the active company.

    Args:
        request: The current request (``request.company`` set).
        target: The record's rules.
        obj: The record.

    Returns:
        True when the record belongs to (or is shared with) the active
        company, and payroll records only for users who may see salaries. A
        group-wide record (a company itself) may be opened from any company
        the user can see.
    """
    if target.group_wide:
        visible = {c.pk for c in request.tenant.companies}  # type: ignore[attr-defined]
        if not visible.intersection(target.companies(obj)):
            return False
    elif request.company.pk not in target.companies(obj):  # type: ignore[attr-defined]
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


def _folder(request: HttpRequest, value: str, company_id: int | None = None) -> Folder | None:
    """Look up a folder of a company from a form or query value.

    Args:
        request: The current request.
        value: Folder id as text; empty for no folder.
        company_id: The company the folder must belong to; the active
            company when None.

    Returns:
        The folder, or None when ``value`` is empty.

    Raises:
        Http404: For an id that is not a folder of that company.
    """
    if not value:
        return None
    if not value.isdigit():
        raise Http404("No such folder")
    company_id = company_id or request.company.pk  # type: ignore[attr-defined]
    return get_object_or_404(Folder, pk=int(value), company_id=company_id)


def _check_group_write(request: HttpRequest, target: Target, obj: Model) -> None:
    """Refuse a change to a group-wide record in a company where the user may only read.

    Args:
        request: The current request.
        target: The record's rules.
        obj: The record.

    Raises:
        PermissionDenied: If the user's role in the record's company is read-only.
    """
    if target.group_wide and not may_write_in(request, target.owner(obj)):
        raise PermissionDenied("Your role in that company is read-only.")


def _safe_next(request: HttpRequest, nxt: str) -> str:
    """Return ``nxt`` if it is a URL on this site, else an empty string.

    Args:
        request: The current request.
        nxt: A URL from the query string or form.

    Returns:
        The URL or "".
    """
    ok = nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure())
    return nxt if ok else ""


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
    _check_group_write(request, target, obj)
    files = request.FILES.getlist("files")
    if not files:
        messages.error(request, "Choose a file to attach.")
        return _back(request, target.url(obj))
    try:
        added = services.add(
            obj,
            files,
            request.user,
            request.POST.get("note", ""),
            folder=_folder(request, request.POST.get("folder", ""), target.owner(obj)),
            tags=request.POST.get("tags", ""),
        )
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
    if target is not None and obj is not None:
        _check_group_write(request, target, obj)
    try:
        services.remove(att, request.user)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"{att.name} removed. The file stays in the archive.")
    return _back(request, fallback)


@xframe_options_sameorigin
@company_view("documents")
def download(request: HttpRequest, pk: int) -> HttpResponse:
    """Open or download an attachment.

    PDFs and common images open in the browser; other types are downloaded.
    Pages of Ledgerax itself may show the file in a frame (the receipt
    review screen previews the PDF next to the form).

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


TYPE_CUSTOMERS = "crm.contact:customer"
TYPE_SUPPLIERS = "crm.contact:supplier"


def _type_choices(labels: list[str]) -> list[tuple[str, str]]:
    """Record types for the archive filter; contacts split into customers and suppliers.

    Args:
        labels: Labels the user may see.

    Returns:
        ``(value, title)`` pairs.
    """
    out: list[tuple[str, str]] = []
    for label in labels:
        if label == "crm.contact":
            out += [(TYPE_CUSTOMERS, "Customer"), (TYPE_SUPPLIERS, "Supplier")]
        else:
            out.append((label, TARGETS[label].title))
    return out


def _filter_type(qs: QuerySet[Attachment], kind: str, company_id: int) -> QuerySet[Attachment]:
    """Limit files to one record type.

    Args:
        qs: Files.
        kind: A value from :func:`_type_choices`.
        company_id: The active company (for the customer/supplier split).

    Returns:
        The filtered files.
    """
    label, _, role = kind.partition(":")
    app_label, model = label.split(".")
    qs = qs.filter(content_type__app_label=app_label, content_type__model=model)
    if role:
        contacts = Contact.objects.filter(company_id=company_id, **{f"is_{role}": True})
        qs = qs.filter(object_id__in=contacts.values("pk"))
    return qs


@company_view("documents")
def archive(request: HttpRequest) -> HttpResponse:
    """The company's documents: folders, files and search.

    Without filters it shows one folder at a time (its subfolders and the
    files filed in it; the top level shows files without a folder). A search,
    type or tag filter, or ``view=all``, lists matching files from the current
    folder and everything below it.

    Args:
        request: GET with optional ``folder``, ``view=all``, ``type``, ``tag``,
            ``q`` (file name or note), ``removed=1`` and ``page``.

    Returns:
        The documents page.
    """
    company = request.company  # type: ignore[attr-defined]
    labels = _visible_labels(request)
    choices = _type_choices(labels)
    current = _folder(request, request.GET.get("folder", ""))
    qs = Attachment.objects.filter(company=company).select_related(
        "content_type", "uploaded_by", "removed_by", "folder"
    )
    allowed = Q()
    for label in labels:
        app_label, model = label.split(".")
        allowed |= Q(content_type__app_label=app_label, content_type__model=model)
    qs = qs.filter(allowed)
    kind = request.GET.get("type", "")
    if kind not in dict(choices):
        kind = ""
    tag = request.GET.get("tag", "").strip()
    q = request.GET.get("q", "").strip()
    show_all = request.GET.get("view") == "all"
    searching = bool(kind or tag or q or show_all)
    if kind:
        qs = _filter_type(qs, kind, company.pk)
    if tag:
        qs = folders.tagged(qs, tag)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(note__icontains=q))
    show_removed = request.GET.get("removed") == "1"
    if not show_removed:
        qs = qs.filter(removed_at__isnull=True)
    subfolders = Folder.objects.filter(company=company)
    if searching:
        if current is not None:
            qs = qs.filter(folder_id__in=current.descendant_ids())
        subfolders = folders.tagged(subfolders, tag) if tag else subfolders.none()
        if current is not None:
            subfolders = subfolders.filter(pk__in=current.descendant_ids()[1:])
    else:
        qs = qs.filter(folder=current)
        subfolders = subfolders.filter(parent=current)
    subfolders = subfolders.annotate(
        n_files=Count("attachments", filter=Q(attachments__removed_at__isnull=True)),
        n_folders=Count("children", distinct=True),
    )
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    items: list[dict[str, Any]] = []
    for att in page.object_list:
        obj = att.target
        target = target_for(obj) if obj is not None else None
        items.append(
            {
                "a": att,
                "record": obj,
                "kind": target.kind(obj) if target and obj is not None else "Record",
                "url": target.url(obj) if target and obj is not None else "",
            }
        )
    context = {
        "items": items,
        "page": page,
        "types": choices,
        "kind": kind,
        "tag": tag,
        "q": q,
        "show_all": show_all,
        "searching": searching,
        "show_removed": show_removed,
        "total": page.paginator.count,
        "current": current,
        "crumbs": current.ancestors() if current else [],
        "subfolders": subfolders,
        "all_folders": folders.folder_choices(company),
        "tags": folders.tag_counts(company)[:30],
        "company": company,
        "accept": services.ACCEPT,
        "pack_years": _pack_years(request),
    }
    return shell(request, "attachments/archive.html", context, "documents")


def _pack_years(request: HttpRequest) -> list[FiscalYear]:
    """The years whose accountant pack the user may download.

    Args:
        request: The current request.

    Returns:
        The latest years, newest first; empty without permission.
    """
    if not may_download(request):
        return []
    with system_setup():
        return fiscal_years(request.company)[:7]  # type: ignore[attr-defined]


def _archive_url(folder: Folder | None) -> str:
    """URL of the documents page opened at a folder.

    Args:
        folder: The folder, or None for the top level.

    Returns:
        The URL.
    """
    url = reverse("attachments:archive")
    return f"{url}?folder={folder.pk}" if folder else url


@company_view("documents")
@require_POST
def folder_create(request: HttpRequest) -> HttpResponse:
    """Make a folder in the current folder.

    Args:
        request: POST with ``name``, optional ``parent`` and ``tags``.

    Returns:
        A redirect to the new folder, or back with an error.
    """
    parent = _folder(request, request.POST.get("parent", ""))
    try:
        folder = folders.create_folder(
            request.company,  # type: ignore[attr-defined]
            request.POST.get("name", ""),
            parent,
            request.POST.get("tags", ""),
            request.user,
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect(_archive_url(parent))
    messages.success(request, f"Folder “{folder.name}” created.")
    return redirect(_archive_url(folder))


@company_view("documents")
def folder_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Rename, move, tag or delete a folder.

    Args:
        request: GET for the form; POST with ``name``, ``parent`` and ``tags``,
            or ``delete``.
        pk: Folder id.

    Returns:
        The form, or a redirect.
    """
    folder = get_object_or_404(Folder, pk=pk, company=request.company)  # type: ignore[attr-defined]
    error = ""
    if request.method == "POST":
        parent = folder.parent
        try:
            if "delete" in request.POST:
                folders.delete_folder(folder)
                messages.success(request, f"Folder “{folder.name}” deleted.")
                return redirect(_archive_url(parent))
            folders.update_folder(
                folder,
                request.POST.get("name", ""),
                _folder(request, request.POST.get("parent", "")),
                request.POST.get("tags", ""),
            )
        except ValidationError as exc:
            error = exc.messages[0]
            folder.refresh_from_db()
        else:
            messages.success(request, "Folder saved.")
            return redirect(_archive_url(folder))
    below = set(folder.descendant_ids())
    context = {
        "folder": folder,
        "parents": [
            f
            for f in folders.folder_choices(request.company)  # type: ignore[attr-defined]
            if f.pk not in below
        ],
        "error": error,
    }
    return shell(request, "attachments/folder_form.html", context, "documents")


@company_view("documents")
def attachment_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """File a document in a folder and change its tags and note.

    Args:
        request: GET for the form; POST with ``folder``, ``tags``, ``note`` and
            optional ``next``.
        pk: Attachment id.

    Returns:
        The form, or a redirect.
    """
    att = _attachment(request, pk)
    if att.company_id != request.company.pk:  # type: ignore[attr-defined]
        raise Http404("Edit it from the company that owns it")
    error = ""
    if request.method == "POST":
        try:
            folders.edit_attachment(
                att,
                _folder(request, request.POST.get("folder", "")),
                request.POST.get("tags", ""),
                request.POST.get("note", ""),
            )
        except ValidationError as exc:
            error = exc.messages[0]
        else:
            messages.success(request, f"{att.name} saved.")
            return _back(request, _archive_url(att.folder))
    obj = att.target
    target = target_for(obj) if obj is not None else None
    context = {
        "a": att,
        "comments": att.comments.select_related("author"),
        "record": obj,
        "kind": target.kind(obj) if target and obj is not None else "Record",
        "record_url": target.url(obj) if target and obj is not None else "",
        "folders": folders.folder_choices(request.company),  # type: ignore[attr-defined]
        "error": error,
        "next": _safe_next(request, request.GET.get("next", "")),
        "lock": services.lock_reason(att, obj),
    }
    return shell(request, "attachments/attachment_form.html", context, "documents")


@company_view("documents")
@require_POST
def move(request: HttpRequest) -> HttpResponse:
    """Move the ticked files into a folder.

    Args:
        request: POST with ``ids`` (several), ``to`` (folder id or empty) and ``next``.

    Returns:
        A redirect back.
    """
    company = request.company  # type: ignore[attr-defined]
    target = _folder(request, request.POST.get("to", ""))
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    atts = [_attachment(request, i) for i in ids]
    if not atts:
        messages.error(request, "Tick the files to move first.")
    else:
        try:
            n = folders.file_attachments(company, atts, target)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            where = target.path if target else "no folder"
            messages.success(request, f"{n} file{'s' if n != 1 else ''} moved to {where}.")
    return _back(request, _archive_url(target))


@company_view("documents")
@require_POST
def comment(request: HttpRequest, pk: int) -> HttpResponse:
    """Write a comment on a file.

    Args:
        request: POST with ``body`` and optional ``next``.
        pk: Attachment id.

    Returns:
        A redirect back.
    """
    att = _attachment(request, pk)
    obj = att.target
    target = target_for(obj) if obj is not None else None
    if target is not None and obj is not None:
        _check_group_write(request, target, obj)
    try:
        services.add_comment(att, request.user, request.POST.get("body", ""))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, f"Comment added to {att.name}.")
    return _back(request, reverse("attachments:edit", args=[att.pk]))


@company_view("documents")
@require_POST
def comment_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete one's own comment.

    Args:
        request: POST with optional ``next``.
        pk: Comment id.

    Returns:
        A redirect back.
    """
    note = get_object_or_404(AttachmentComment.objects.select_related("attachment"), pk=pk)
    att = _attachment(request, note.attachment_id)
    try:
        services.delete_comment(note, request.user)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, "Comment deleted.")
    return _back(request, reverse("attachments:edit", args=[att.pk]))
