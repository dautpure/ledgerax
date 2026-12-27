"""Add, list and remove attachments, with the file checks and retention rules.

Rules:

* Only known file types are accepted (PDF, images, e-invoice XML, office
  files, e-mails), up to :data:`MAX_BYTES`. The first bytes must match the
  extension, so a renamed program cannot pass as a PDF.
* The same file cannot be attached twice to one record.
* Removing hides the attachment and keeps the file. It is allowed while the
  record is not yet booked, or within :data:`GRACE` after upload (a wrong
  file). After that the attachment is proof and stays until ``retain_until``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Count, Model, QuerySet
from django.utils import timezone

from ledgerax.attachments.models import (
    Attachment,
    AttachmentComment,
    Folder,
    clean_tags,
    retention_end,
)
from ledgerax.attachments.registry import Target, target_for
from ledgerax.core import audit

#: Largest file accepted, in bytes (20 MB: a multi-page colour scan).
MAX_BYTES = 20 * 1024 * 1024
#: Most files accepted in one upload.
MAX_FILES = 10
#: How long after upload a wrong file can still be removed from a booked record.
GRACE = dt.timedelta(hours=24)

#: Extension -> content type and accepted first bytes.
type FileTypes = dict[str, tuple[str, tuple[bytes, ...]]]

_OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
_ZIP = (b"PK\x03\x04",)

#: Accepted extensions: content type and the byte signatures the file must start with
#: (empty for plain-text formats).
FILE_TYPES: FileTypes = {
    ".pdf": ("application/pdf", (b"%PDF-",)),
    ".png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    ".webp": ("image/webp", (b"RIFF",)),
    ".heic": ("image/heic", ()),
    ".heif": ("image/heif", ()),
    ".tif": ("image/tiff", (b"II*\x00", b"MM\x00*")),
    ".tiff": ("image/tiff", (b"II*\x00", b"MM\x00*")),
    ".xml": ("application/xml", ()),
    ".txt": ("text/plain", ()),
    ".csv": ("text/csv", ()),
    ".eml": ("message/rfc822", ()),
    ".msg": ("application/vnd.ms-outlook", _OLE),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        _ZIP,
    ),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", _ZIP),
    ".odt": ("application/vnd.oasis.opendocument.text", _ZIP),
    ".ods": ("application/vnd.oasis.opendocument.spreadsheet", _ZIP),
    ".doc": ("application/msword", _OLE),
    ".xls": ("application/vnd.ms-excel", _OLE),
}

#: Value for the file input's ``accept`` attribute.
ACCEPT = ",".join(FILE_TYPES)

#: Types a browser may show inline; everything else is downloaded.
INLINE_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"})


@dataclass(frozen=True)
class Row:
    """An attachment as shown on a record's card.

    Attributes:
        attachment: The attachment.
        can_remove: Whether the current user may remove it now.
        lock_reason: Why it cannot be removed, for the tooltip.
    """

    attachment: Attachment
    can_remove: bool
    lock_reason: str


def check_file(upload: UploadedFile, extra: FileTypes | None = None) -> str:
    """Check one uploaded file and return its content type.

    Args:
        upload: The file from the form.
        extra: File types accepted on top of :data:`FILE_TYPES`.

    Returns:
        The content type to store and serve it with.

    Raises:
        ValidationError: Unknown type, too large, empty, or content that does
            not match the extension.
    """
    name = upload.name or ""
    ext = PurePosixPath(name).suffix.lower()
    types = FILE_TYPES | (extra or {})
    if ext not in types:
        raise ValidationError(
            f"{name}: this file type is not accepted. Use PDF, an image, XML or an office file."
        )
    if not upload.size:
        raise ValidationError(f"{name}: the file is empty.")
    if upload.size > MAX_BYTES:
        raise ValidationError(f"{name}: larger than {MAX_BYTES // (1024 * 1024)} MB.")
    mime, signatures = types[ext]
    upload.seek(0)
    head = upload.read(16)
    upload.seek(0)
    if signatures and not head.startswith(signatures):
        raise ValidationError(f"{name}: the content is not a real {ext.lstrip('.').upper()} file.")
    if ext == ".webp" and head[8:12] != b"WEBP":
        raise ValidationError(f"{name}: the content is not a real WEBP file.")
    return mime


def check_files(
    uploads: Iterable[UploadedFile], extra: FileTypes | None = None
) -> list[UploadedFile]:
    """Check a batch of uploads before anything is saved.

    Args:
        uploads: Files from one form.
        extra: File types accepted on top of :data:`FILE_TYPES`.

    Returns:
        The files as a list.

    Raises:
        ValidationError: With one message per bad file, or when there are too many.
    """
    files = list(uploads)
    if len(files) > MAX_FILES:
        raise ValidationError(f"Attach at most {MAX_FILES} files at a time.")
    errors = []
    for f in files:
        try:
            check_file(f, extra)
        except ValidationError as exc:
            errors.extend(exc.messages)
    if errors:
        raise ValidationError(errors)
    return files


def _sha256(upload: UploadedFile) -> str:
    """Hash an upload without reading it into memory at once.

    Args:
        upload: The file.

    Returns:
        Hex SHA-256 of its content.
    """
    digest = hashlib.sha256()
    upload.seek(0)
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    return digest.hexdigest()


def _target(obj: Model) -> Target:
    """Return the registry entry of a record or fail loudly.

    Args:
        obj: The record.

    Returns:
        Its target rules.

    Raises:
        ValueError: If the record type does not take attachments.
    """
    target = target_for(obj)
    if target is None:
        raise ValueError(f"{obj._meta.label} does not take attachments")
    return target


def for_record(obj: Model, *, include_removed: bool = False) -> QuerySet[Attachment]:
    """Attachments of one record, newest first.

    Args:
        obj: The record.
        include_removed: Also return attachments that were removed.

    Returns:
        A queryset.
    """
    qs = (
        Attachment.objects.filter(
            content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk
        )
        .select_related("uploaded_by", "removed_by", "folder")
        .prefetch_related("comments__author")
        .annotate(n_comments=Count("comments"))
    )
    return qs if include_removed else qs.filter(removed_at__isnull=True)


def add(
    obj: Model,
    uploads: Iterable[UploadedFile],
    user: object,
    note: str = "",
    *,
    folder: Folder | None = None,
    tags: str | Iterable[str] = "",
    category: str = "",
    reference: str = "",
    generated: bool = False,
    process: str = "",
    period: str = "",
    version: int | None = None,
    extra_types: FileTypes | None = None,
) -> list[Attachment]:
    """Attach files to a record.

    Args:
        obj: The record (must be in :data:`~ledgerax.attachments.registry.TARGETS`).
        uploads: Uploaded files; they are checked first and nothing is saved
            if one is wrong.
        user: Who uploads them.
        note: Optional description for every file.
        folder: Folder to file them in (must belong to the record's company).
        tags: Tags for every file, comma-separated or a list.
        category: Document type, one of the record type's
            :attr:`~ledgerax.attachments.registry.Target.categories`.
        reference: What a generated file was made from, e.g. ``payslip:42``.
        generated: The file was made by Ledgerax, not uploaded by a person.
        process: Process that produced a generated file (see :func:`file_generated`).
        period: Period a generated file covers, e.g. ``2026-12``.
        version: Version number of a generated file.
        extra_types: File types accepted on top of :data:`FILE_TYPES`, for a
            screen that already checked the content (bank statements).

    Returns:
        The new attachments.

    Raises:
        ValidationError: If a file is refused or already attached to the record,
            the folder belongs to another company, or the type is unknown.
    """
    target = _target(obj)
    files = check_files(uploads, extra_types)
    company_id = target.owner(obj)
    if folder is not None and folder.company_id != company_id:
        raise ValidationError("That folder belongs to another company.")
    if category and category not in dict(target.categories):
        raise ValidationError("Pick a document type from the list.")
    keep = retention_for(target, obj, category)
    tag_list = clean_tags(tags if isinstance(tags, str) else list(tags))
    existing = set(for_record(obj).values_list("sha256", flat=True))
    digests = []
    for f in files:
        digest = _sha256(f)
        if digest in existing:
            raise ValidationError(f"{f.name}: this file is already attached.")
        existing.add(digest)
        digests.append(digest)
    created: list[Attachment] = []
    content_type = ContentType.objects.get_for_model(obj)
    with transaction.atomic():
        for f, digest in zip(files, digests, strict=True):
            att = Attachment(
                account_id=obj.account_id,  # type: ignore[attr-defined]
                company_id=company_id,
                content_type=content_type,
                object_id=obj.pk,
                name=PurePosixPath(f.name or "file").name[:255],
                mime_type=check_file(f, extra_types),
                size=f.size or 0,
                sha256=digest,
                note=note[:200],
                folder=folder,
                tags=tag_list,
                category=category,
                reference=reference[:60],
                generated=generated,
                process=process[:40],
                period=period[:20],
                version=version,
                retain_until=keep,
                uploaded_by=user if getattr(user, "pk", None) else None,  # type: ignore[misc]
            )
            att.file.save(att.name, f, save=False)
            att.save()
            audit.record(
                "attachment.add",
                obj=att,
                summary=f"{att.name} attached to {target.kind(obj).lower()} {obj}",
                changes={"record": f"{target.label}:{obj.pk}", "sha256": digest, "size": att.size},
            )
            created.append(att)
    return created


def retention_for(
    target: Target, obj: Model, category: str = "", today: dt.date | None = None
) -> dt.date:
    """Last day a file added today to a record must be kept.

    Args:
        target: The record's rules.
        obj: The record.
        category: The file's document type.
        today: Reference date (for tests).

    Returns:
        The general 7-year date, or the record type's own rule when that is later.
    """
    today = today or timezone.localdate()
    keep = retention_end(today)
    extra = target.keep_until(obj, category) if target.keep_until else None
    return max(keep, extra) if extra else keep


def extend_retention(obj: Model, today: dt.date | None = None) -> int:
    """Move the retention date of a record's files later where its rules now ask for that.

    Used for employees: while they are employed the date rolls forward,
    and once the employment ends it becomes a fixed number of years after
    that. Dates are never moved earlier (the database refuses that too).

    Args:
        obj: The record.
        today: Reference date (for tests).

    Returns:
        Number of files whose date moved.
    """
    target = _target(obj)
    if target.keep_until is None:
        return 0
    moved = 0
    for att in for_record(obj, include_removed=True):
        keep = target.keep_until(obj, att.category)
        if keep and keep > att.retain_until:
            Attachment.objects.filter(pk=att.pk).update(retain_until=keep)
            moved += 1
    return moved


def file_generated(
    obj: Model,
    content: bytes,
    *,
    document: str,
    period: str,
    reference: str,
    process: str,
    note: str,
    user: object = None,
    category: str = "",
    tags: Iterable[str] = (),
    company_slug: str = "",
    subject: str = "",
) -> Attachment | None:
    """File a document Ledgerax generated, as a new version that never overwrites.

    Each source (``reference``, e.g. ``payslip:42``) gets version 1, 2, 3...
    The newest version is the one shown on the record; older versions are
    withdrawn ("replaced by v3") but kept for the whole retention period.
    When the content is the same as the current version, nothing is filed.

    The file name is readable when downloaded or sent on:
    ``<document>_<company>_<subject>_<period>_v<n>.pdf``.

    Args:
        obj: The record it belongs to (an employee, a VAT period...).
        content: The PDF.
        document: Short Dutch document name for the file name, e.g. ``loonstrook``.
        period: Sortable period it covers: ``2026-12``, ``2026-Q4`` or ``2026``.
        reference: What it was made from; versions are counted per reference.
        process: Process code that produced it, e.g. ``pay-run``.
        note: Note shown next to the file, e.g. "Payslip December 2026".
        user: Who caused it.
        category: Document type within the record, if the record has types.
        tags: Extra tags.
        company_slug: Short company name for the file name, e.g. ``mansvelt-holding``.
        subject: Who or what it is about, e.g. the employee number.

    Returns:
        The new version, or None when the current version has the same content.

    Raises:
        ValidationError: If the file is refused (see :func:`add`).
    """
    from django.core.files.uploadedfile import SimpleUploadedFile

    every = for_record(obj, include_removed=True).filter(generated=True, reference=reference)
    live = [a for a in every if not a.is_removed]
    probe = SimpleUploadedFile("probe.pdf", content, "application/pdf")
    digest = _sha256(probe)
    if any(a.sha256 == digest for a in live):
        return None
    version = max([a.version or 0 for a in every] + [len(every)]) + 1
    parts = [document, company_slug, subject, period, f"v{version}"]
    name = "_".join(p for p in parts if p) + ".pdf"
    with transaction.atomic():
        for a in live:
            withdraw(a, f"replaced by v{version}")
        (att,) = add(
            obj,
            [SimpleUploadedFile(name, content, "application/pdf")],
            user,
            note,
            tags=[*tags, period[:4]] if period else list(tags),
            category=category,
            reference=reference,
            generated=True,
            process=process,
            period=period,
            version=version,
        )
    return att


def company_slug(company: object) -> str:
    """Short company name for generated file names, e.g. ``mansvelt-holding``.

    Args:
        company: A :class:`~ledgerax.tenancy.models.Company`.

    Returns:
        The slug without the legal form, at most 30 characters.
    """
    from django.utils.text import slugify

    slug = slugify(getattr(company, "name", ""))
    for suffix in ("-b-v", "-bv", "-n-v"):
        slug = slug.removesuffix(suffix)
    return slug[:30].strip("-")


def versions(att: Attachment) -> QuerySet[Attachment]:
    """Every version of a generated file, newest first, including withdrawn ones.

    Args:
        att: One version.

    Returns:
        The versions made from the same source for the same record.
    """
    return Attachment.objects.filter(
        content_type_id=att.content_type_id,
        object_id=att.object_id,
        generated=True,
        reference=att.reference,
    ).order_by("-version", "-uploaded_at")


def withdraw(att: Attachment, why: str) -> None:
    """Hide a file Ledgerax filed itself because what it belongs to changed.

    The file is kept, like every removed file; a person cannot remove such a
    file themselves (see :func:`lock_reason`).

    Args:
        att: A generated attachment, or the file of a deleted statement upload.
        why: Reason for the activity log, e.g. "pay run 03-2026 undone".
    """
    if att.is_removed:
        return
    att.removed_at = timezone.now()
    att.save(update_fields=["removed_at"])
    audit.record("attachment.withdraw", obj=att, summary=f"{att.name} withdrawn: {why}")


def add_comment(att: Attachment, user: object, body: str) -> AttachmentComment:
    """Write a comment on a file.

    Args:
        att: The file.
        user: The author.
        body: The text (at most 2,000 characters).

    Returns:
        The comment.

    Raises:
        ValidationError: When the text is empty or too long.
    """
    body = body.strip()
    if not body:
        raise ValidationError("Write a comment first.")
    if len(body) > 2000:
        raise ValidationError("A comment can be at most 2,000 characters.")
    comment = AttachmentComment.objects.create(
        account_id=att.account_id,
        attachment=att,
        author=user if getattr(user, "pk", None) else None,  # type: ignore[misc]
        body=body,
    )
    audit.record("attachment.comment", obj=att, summary=f"Comment on {att.name}")
    return comment


def delete_comment(comment: AttachmentComment, user: object) -> None:
    """Delete one's own comment.

    Args:
        comment: The comment.
        user: Who deletes it; must be its author.

    Raises:
        ValidationError: When someone else wrote it.
    """
    if comment.author_id is None or comment.author_id != getattr(user, "pk", None):
        raise ValidationError("You can only delete your own comments.")
    audit.record(
        "attachment.comment_delete",
        obj=comment.attachment,
        summary=f"Comment deleted on {comment.attachment.name}",
        changes={"body": comment.body},
    )
    comment.delete()


def lock_reason(att: Attachment, obj: Model | None, now: dt.datetime | None = None) -> str:
    """Explain why an attachment cannot be removed, or return "" if it can.

    Args:
        att: The attachment.
        obj: Its record (None if the record is gone).
        now: Current time (for tests).

    Returns:
        A short reason, empty when removal is allowed.
    """
    if att.is_removed:
        return "Already removed."
    if att.generated:
        return "Filed by Ledgerax from the booked payroll; undo the pay run to withdraw it."
    target = target_for(obj) if obj is not None else None
    if target is None or not target.is_final(obj):
        return ""
    now = now or timezone.now()
    if now - att.uploaded_at <= GRACE:
        return ""
    return (
        f"Proof for a booked {target.kind(obj).lower()}: kept until "
        f"{att.retain_until:%d-%m-%Y} (7-year retention)."
    )


def rows(obj: Model, *, can_write: bool) -> list[Row]:
    """Attachments of a record with what the user may do with each.

    Args:
        obj: The record.
        can_write: Whether the user may change data in the company.

    Returns:
        Rows for the attachments card.
    """
    now = timezone.now()
    out = []
    for att in for_record(obj):
        reason = lock_reason(att, obj, now)
        out.append(Row(att, can_write and not reason, reason))
    return out


def remove(att: Attachment, user: object) -> None:
    """Remove an attachment from its record; the file itself is kept.

    Args:
        att: The attachment.
        user: Who removes it.

    Raises:
        ValidationError: If it is locked as proof for a booked record.
    """
    reason = lock_reason(att, att.target)
    if reason:
        raise ValidationError(reason)
    att.removed_at = timezone.now()
    att.removed_by = user if getattr(user, "pk", None) else None  # type: ignore[assignment]
    att.save(update_fields=["removed_at", "removed_by"])
    audit.record("attachment.remove", obj=att, summary=f"{att.name} removed from its record")


def attachment_counts(records: Iterable[Model]) -> dict[int, int]:
    """Count the attachments of several records of the same type in one query.

    Args:
        records: Records of one model.

    Returns:
        Record id -> number of attachments that were not removed.
    """
    records = list(records)
    if not records:
        return {}
    content_type = ContentType.objects.get_for_model(records[0])
    rows = (
        Attachment.objects.filter(
            content_type=content_type,
            object_id__in=[r.pk for r in records],
            removed_at__isnull=True,
        )
        .values("object_id")
        .annotate(n=Count("pk"))
    )
    return {r["object_id"]: r["n"] for r in rows}
