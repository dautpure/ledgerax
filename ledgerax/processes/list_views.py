"""Actions on the user's own process lists ("My processes") and the "Add to" pickers.

A list is personal, so anyone who can open the Processes page may organise
their own folders, also with a read-only role in the company. A read-only
"log in as" session cannot change them.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ledgerax.processes import lists
from ledgerax.processes.models import ProcessFolder, ProcessFolderItem
from ledgerax.processes.views import _board, my_root
from ledgerax.web.access import shell


def own_list(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Decorate a list view: signed in, an active company, and not a "log in as" session for POST.

    Args:
        view: The view.

    Returns:
        The wrapped view; it gets the active company as ``request.company``.
    """

    @login_required
    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        """Run the checks, then the view.

        Raises:
            PermissionDenied: For a change during a read-only "log in as".
        """
        tenant = request.tenant  # type: ignore[attr-defined]
        if tenant.company is None:
            return shell(request, "web/no_access.html", {}, "processes")
        if request.method == "POST" and getattr(request, "login_as", None):
            raise PermissionDenied("A log-in-as session is read-only.")
        request.company = tenant.company  # type: ignore[attr-defined]
        return view(request, *args, **kwargs)

    return wrapped


def _folder(request: HttpRequest, pk: int | str) -> ProcessFolder:
    """One of the user's folders in the active account.

    Args:
        request: The current request.
        pk: Folder id.

    Returns:
        The folder.

    Raises:
        Http404: When it is not the user's.
    """
    try:
        return lists.owned(request.user, request.tenant.account, int(pk))  # type: ignore[arg-type, attr-defined]
    except (ProcessFolder.DoesNotExist, ValueError, TypeError) as exc:
        raise Http404("No such folder.") from exc


def _item(request: HttpRequest, pk: int) -> ProcessFolderItem:
    """A process entry in one of the user's folders.

    Args:
        request: The current request.
        pk: Entry id.

    Returns:
        The entry.

    Raises:
        Http404: When its folder is not the user's.
    """
    item = ProcessFolderItem.objects.select_related("folder").filter(pk=pk).first()
    if item is None or item.folder.user_id != request.user.pk:
        raise Http404("No such entry.")
    return item


def folder_url(folder: ProcessFolder | None) -> str:
    """The Processes page opened at one of the user's folders.

    Args:
        folder: The folder; None (or the root) opens the page itself.

    Returns:
        The URL.
    """
    url = reverse("processes:index")
    if folder is None or folder.pk is None:
        return url
    return f"{url}?folder=my-{folder.pk}"


def _back(request: HttpRequest, fallback: str) -> HttpResponse:
    """Redirect to ``next`` when it is a local URL, else to ``fallback``.

    Args:
        request: POST with an optional ``next``.
        fallback: Where to go otherwise.

    Returns:
        The redirect.
    """
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return redirect(nxt)
    return redirect(fallback)


def _step(request: HttpRequest) -> int:
    """Read the move direction.

    Args:
        request: POST with ``step`` ("up" or "down").

    Returns:
        -1 or 1.
    """
    return -1 if request.POST.get("step") == "up" else 1


@own_list
@require_POST
def folder_new(request: HttpRequest) -> HttpResponse:
    """Make a folder in My processes, or inside one of the user's folders.

    Args:
        request: POST with ``name`` and an optional ``parent``.

    Returns:
        A redirect to the new folder.
    """
    parent_id = request.POST.get("parent", "")
    parent = _folder(request, parent_id) if parent_id else my_root(request)
    try:
        folder = lists.create_folder(parent, request.POST.get("name", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect(folder_url(parent))
    messages.success(request, f"Folder “{folder.name}” made. Add processes to it.")
    return redirect(folder_url(folder))


@own_list
@require_POST
def folder_rename(request: HttpRequest, pk: int) -> HttpResponse:
    """Rename one of the user's folders, the top folder included.

    Args:
        request: POST with ``name``.
        pk: Folder id.

    Returns:
        A redirect back.
    """
    folder = _folder(request, pk)
    try:
        lists.rename(folder, request.POST.get("name", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    return _back(request, folder_url(folder))


@own_list
@require_POST
def folder_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete one of the user's folders with its subfolders.

    The processes stay in the standard folders; only this list changes.

    Args:
        request: POST.
        pk: Folder id.

    Returns:
        A redirect to the folder it was in.
    """
    folder = _folder(request, pk)
    parent = folder.parent
    try:
        lists.delete(folder)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect(folder_url(folder))
    messages.success(
        request, f"Folder “{folder.name}” deleted. The processes themselves are unchanged."
    )
    return redirect(folder_url(parent if parent and not parent.is_root else None))


@own_list
@require_POST
def folder_move(request: HttpRequest, pk: int) -> HttpResponse:
    """Move a folder up or down among its siblings.

    Args:
        request: POST with ``step``.
        pk: Folder id.

    Returns:
        A redirect back.
    """
    folder = _folder(request, pk)
    lists.move_folder(folder, _step(request))
    return _back(request, folder_url(folder))


@own_list
def folder_add(request: HttpRequest, pk: int) -> HttpResponse:
    """Add standard processes to one of the user's folders.

    GET (HTMX) shows the picker with every process for this company; POST adds
    the ticked ones.

    Args:
        request: GET, or POST with ``code`` (one or more).
        pk: Folder id.

    Returns:
        The picker, or a redirect to the folder.
    """
    folder = _folder(request, pk)
    board = _board(request, timezone.localdate())
    if request.method == "POST":
        allowed = {r.process.code for r in board.rows}
        added = sum(
            lists.add_process(folder, code)
            for code in request.POST.getlist("code")
            if code in allowed
        )
        messages.success(
            request, f"{added} process{'es' if added != 1 else ''} added to “{folder.name}”."
        )
        return redirect(folder_url(folder))
    present = set(folder.items.values_list("process_code", flat=True))
    context = {"target": folder, "board": board, "present": present}
    return shell(request, "processes/_add_modal.html", context, "processes")


@own_list
def pick(request: HttpRequest, code: str) -> HttpResponse:
    """Put a standard process in one or more of the user's folders.

    GET (HTMX) shows the folders with the ones it is in ticked; POST makes it
    sit in exactly the ticked folders, plus a new folder when a name is given.

    Args:
        request: GET, or POST with ``folder`` (ids), optional ``new_folder`` and ``next``.
        code: Process code.

    Returns:
        The picker, or a redirect back.

    Raises:
        Http404: For a process that does not apply to the company.
    """
    board = _board(request, timezone.localdate())
    row = board.find(code)
    if row is None:
        raise Http404("No such process for this company.")
    root = my_root(request)
    if request.method == "POST":
        ids = {int(v) for v in request.POST.getlist("folder") if v.isdigit()}
        name = request.POST.get("new_folder", "").strip()
        try:
            if name:
                ids.add(lists.create_folder(root, name).pk)
            added, removed = lists.place(request.user, request.tenant.account, code, ids)  # type: ignore[arg-type, attr-defined]
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            if added or removed:
                messages.success(
                    request, f"“{row.process.title}” is now in {len(ids)} of your folders."
                )
        return _back(request, reverse("processes:index"))
    tree = lists.build_tree(root, {r.process.code: r for r in board.rows})
    inside = {n.folder.pk for n in tree.flat() if any(i.process_code == code for i in n.items)}
    back = request.headers.get("HX-Current-URL") or reverse("processes:index")
    context = {"row": row, "folders": tree.flat(), "inside": inside, "root": tree, "back": back}
    return shell(request, "processes/_pick_modal.html", context, "processes")


@own_list
@require_POST
def item_remove(request: HttpRequest, pk: int) -> HttpResponse:
    """Take a process out of one of the user's folders (the standard process stays).

    Args:
        request: POST.
        pk: Entry id.

    Returns:
        A redirect to the folder.
    """
    item = _item(request, pk)
    folder = item.folder
    item.delete()
    return _back(request, folder_url(folder))


@own_list
@require_POST
def item_move(request: HttpRequest, pk: int) -> HttpResponse:
    """Move a process up or down in one of the user's folders.

    Args:
        request: POST with ``step``.
        pk: Entry id.

    Returns:
        A redirect to the folder.
    """
    item = _item(request, pk)
    lists.move_item(item, _step(request))
    return _back(request, folder_url(item.folder))
