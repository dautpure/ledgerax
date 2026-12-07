"""Folders and tags: organise a company's documents without touching the proof.

Folders can hold folders (up to :data:`~ledgerax.attachments.models.MAX_FOLDER_DEPTH`
levels). Files and folders both carry tags. Filing a file in a folder,
moving it, or changing its tags never changes the file itself, the record it
proves or how long it is kept.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import BooleanField, Count, Func, QuerySet
from django.db.models.expressions import RawSQL

from ledgerax.attachments.models import MAX_FOLDER_DEPTH, Attachment, Folder, clean_tags
from ledgerax.core import audit
from ledgerax.tenancy.models import Company


def _check_name(company: Company, name: str, parent: Folder | None, exclude: int | None) -> str:
    """Validate a folder name among its siblings.

    Args:
        company: The company.
        name: Proposed name.
        parent: The folder it goes in, or None for the top level.
        exclude: Id of the folder being renamed.

    Returns:
        The trimmed name.

    Raises:
        ValidationError: Empty, too long, contains "/", or already used.
    """
    name = " ".join(name.split())
    if not name:
        raise ValidationError("Give the folder a name.")
    if len(name) > 100 or "/" in name:
        raise ValidationError("Use at most 100 characters and no slash in a folder name.")
    clash = Folder.objects.filter(company=company, parent=parent, name__iexact=name)
    if exclude:
        clash = clash.exclude(pk=exclude)
    if clash.exists():
        raise ValidationError(f"There is already a folder called “{name}” here.")
    return name


def _check_parent(company: Company, parent: Folder | None, moving: Folder | None = None) -> None:
    """Check that a folder may go inside ``parent``.

    Args:
        company: The company.
        parent: Target parent folder, or None.
        moving: The folder being moved (to refuse moving it into itself).

    Raises:
        ValidationError: Another company's folder, a loop, or too deep.
    """
    if parent is None:
        return
    if parent.company_id != company.pk:
        raise ValidationError("That folder belongs to another company.")
    if moving is not None and parent.pk in moving.descendant_ids():
        raise ValidationError("A folder can't be moved into itself or one of its subfolders.")
    below = 0
    if moving is not None:
        below = _height(moving)
    if parent.depth + 1 + below > MAX_FOLDER_DEPTH:
        raise ValidationError(f"Folders can be nested at most {MAX_FOLDER_DEPTH} levels deep.")


def _height(folder: Folder) -> int:
    """Number of folder levels below a folder.

    Args:
        folder: The folder.

    Returns:
        0 for a folder without subfolders.
    """
    level, frontier = 0, [folder.pk]
    while True:
        frontier = list(Folder.objects.filter(parent_id__in=frontier).values_list("pk", flat=True))
        if not frontier:
            return level
        level += 1


def create_folder(
    company: Company,
    name: str,
    parent: Folder | None = None,
    tags: str | Iterable[str] = "",
    user: Any = None,
) -> Folder:
    """Make a folder.

    Args:
        company: The company.
        name: Folder name.
        parent: Folder to create it in; None for the top level.
        tags: Comma-separated text or a list.
        user: Who makes it.

    Returns:
        The new folder.

    Raises:
        ValidationError: Bad or duplicate name, or nested too deep.
    """
    _check_parent(company, parent)
    folder = Folder.objects.create(
        account_id=company.account_id,
        company=company,
        parent=parent,
        name=_check_name(company, name, parent, None),
        tags=clean_tags(tags if isinstance(tags, str) else list(tags)),
        created_by=user if getattr(user, "pk", None) else None,
    )
    audit.record("folder.create", obj=folder, summary=f"Folder {folder.path} created")
    return folder


def update_folder(
    folder: Folder, name: str, parent: Folder | None, tags: str | Iterable[str]
) -> Folder:
    """Rename, move or re-tag a folder.

    Args:
        folder: The folder.
        name: New name.
        parent: New parent folder; None for the top level.
        tags: New tags (replace the old ones).

    Returns:
        The folder.

    Raises:
        ValidationError: Bad or duplicate name, a loop, or too deep.
    """
    company = folder.company
    _check_parent(company, parent, moving=folder)
    folder.name = _check_name(company, name, parent, folder.pk)
    folder.parent = parent
    folder.tags = clean_tags(tags if isinstance(tags, str) else list(tags))
    folder.save(update_fields=["name", "parent", "tags"])
    audit.record("folder.update", obj=folder, summary=f"Folder {folder.path} changed")
    return folder


def delete_folder(folder: Folder) -> None:
    """Delete an empty folder.

    Removed files still filed in it move to the top level.

    Args:
        folder: The folder.

    Raises:
        ValidationError: When it still holds folders or files.
    """
    if folder.children.exists():
        raise ValidationError("Move or delete the folders inside it first.")
    if folder.attachments.filter(removed_at__isnull=True).exists():
        raise ValidationError("Move the files out of the folder first.")
    path = folder.path
    with transaction.atomic():
        folder.attachments.update(folder=None)
        audit.record("folder.delete", obj=folder, summary=f"Folder {path} deleted")
        folder.delete()


def file_attachments(
    company: Company, attachments: Iterable[Attachment], folder: Folder | None
) -> int:
    """Move files into a folder (or to the top level).

    Args:
        company: The active company; every file and the folder must be its own.
        attachments: The files.
        folder: Target folder, or None for no folder.

    Returns:
        Number of files moved.

    Raises:
        ValidationError: When a file or the folder belongs to another company.
    """
    atts = list(attachments)
    if folder is not None and folder.company_id != company.pk:
        raise ValidationError("That folder belongs to another company.")
    if any(a.company_id != company.pk for a in atts):
        raise ValidationError("Only this company's files can be filed here.")
    ids = [a.pk for a in atts]
    Attachment.objects.filter(pk__in=ids).update(folder=folder)
    for a in atts:
        audit.record(
            "attachment.file",
            obj=a,
            summary=f"{a.name} moved to {folder.path if folder else 'no folder'}",
        )
    return len(ids)


def edit_attachment(
    att: Attachment, folder: Folder | None, tags: str | Iterable[str], note: str
) -> Attachment:
    """Change where a file is filed, its tags and its note.

    Args:
        att: The file.
        folder: Folder to file it in, or None.
        tags: New tags (replace the old ones).
        note: New note.

    Returns:
        The file.

    Raises:
        ValidationError: When the folder belongs to another company.
    """
    if folder is not None and folder.company_id != att.company_id:
        raise ValidationError("That folder belongs to another company.")
    att.folder = folder
    att.tags = clean_tags(tags if isinstance(tags, str) else list(tags))
    att.note = note.strip()[:200]
    att.save(update_fields=["folder", "tags", "note"])
    audit.record(
        "attachment.edit",
        obj=att,
        summary=f"{att.name}: folder, tags or note changed",
        changes={"folder": folder.path if folder else "", "tags": att.tags},
    )
    return att


def folder_choices(company: Company) -> list[Folder]:
    """Every folder of a company in tree order, for pickers.

    Args:
        company: The company.

    Returns:
        Folders sorted by full path (``path`` and ``depth`` are cheap to read).
    """
    folders = list(Folder.objects.filter(company=company))
    by_id = {f.pk: f for f in folders}
    for f in folders:  # resolve parents from memory, not one query each
        if f.parent_id:
            f.parent = by_id.get(f.parent_id)
    return sorted(folders, key=lambda f: f.path.lower())


class _Unnest(Func):
    """SQL ``unnest(array)``: one row per tag."""

    function = "unnest"


def tag_counts(company: Company) -> list[tuple[str, int]]:
    """Tags used on a company's files and folders, with how often.

    Args:
        company: The company.

    Returns:
        ``(tag, count)`` pairs, most used first.
    """
    counts: dict[str, list[Any]] = {}
    for qs in (
        Attachment.objects.filter(company=company, removed_at__isnull=True),
        Folder.objects.filter(company=company),
    ):
        rows = qs.annotate(tag=_Unnest("tags")).values("tag").annotate(n=Count("pk"))
        for row in rows:
            key = row["tag"].lower()
            entry = counts.setdefault(key, [row["tag"], 0])
            entry[1] += row["n"]
    return sorted(((t, n) for t, n in counts.values()), key=lambda x: (-x[1], x[0].lower()))


def tagged(qs: QuerySet[Any], tag: str) -> QuerySet[Any]:
    """Filter files or folders on a tag, ignoring case.

    Args:
        qs: Files or folders.
        tag: The tag.

    Returns:
        The filtered queryset.
    """
    table = qs.model._meta.db_table
    sql = f"EXISTS (SELECT 1 FROM unnest({table}.tags) AS t WHERE lower(t) = lower(%s))"  # noqa: S608 - table name comes from the model; the tag is a parameter
    has_tag = RawSQL(  # noqa: S611 - see above
        sql,
        [tag],
        output_field=BooleanField(),
    )
    return qs.alias(has_tag=has_tag).filter(has_tag=True)
