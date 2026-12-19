"""The attachment row: one uploaded file linked to one record of a company.

Files are never deleted by the app. "Remove" hides an attachment and records
who removed it and when; the file stays in storage. In AWS the documents
bucket also has S3 Object Lock with a default retention of seven years, so
even a deleted row cannot take the file with it. The database refuses to
delete an attachment row, or to change which file and record it points to,
while its retention period runs (``attachments.0001_initial``).
"""

from __future__ import annotations

import datetime as dt
import uuid
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.core.files.storage import Storage, storages
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from ledgerax.tenancy.models import Company, TenantModel

if TYPE_CHECKING:
    from django.db.models import Model

#: Deepest folder nesting allowed (a folder at depth 1 is a top-level folder).
MAX_FOLDER_DEPTH = 8
#: Most tags on one file or folder.
MAX_TAGS = 10
#: Longest tag.
TAG_LENGTH = 40

#: Years an attachment is kept after the year it was added (Dutch bewaarplicht).
RETENTION_YEARS = 7


def attachment_storage() -> Storage:
    """Return the storage that holds attachments.

    The S3 documents bucket when ``DOCUMENTS_BUCKET`` is set, else the local
    disk (see ``STORAGES["attachments"]`` in the settings).

    Returns:
        The configured storage backend.
    """
    return storages["attachments"]


def attachment_path(instance: Attachment, filename: str) -> str:
    """Build the storage key of a new file.

    Keys never reuse the user's file name, so two uploads cannot overwrite
    each other and a name cannot escape its folder.

    Args:
        instance: The attachment being saved.
        filename: The uploaded file's name; only its extension is kept.

    Returns:
        ``attachments/<account>/<company>/<yyyy>/<mm>/<uuid><ext>``.
    """
    ext = PurePosixPath(filename).suffix.lower()[:10]
    now = timezone.localdate()
    return (
        f"attachments/{instance.account_id}/{instance.company_id}/"
        f"{now:%Y}/{now:%m}/{uuid.uuid4().hex}{ext}"
    )


def retention_end(on: dt.date) -> dt.date:
    """Return the last day an attachment added on a date must be kept.

    Args:
        on: Date the file was added.

    Returns:
        31 December, seven years after that year.
    """
    return dt.date(on.year + RETENTION_YEARS, 12, 31)


def clean_tags(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Turn user input into a tidy tag list.

    Args:
        raw: Comma-separated text, or a list of tags.

    Returns:
        Trimmed tags without "#" or duplicates (case-insensitive), in input
        order, at most :data:`MAX_TAGS`, each at most :data:`TAG_LENGTH` long.
    """
    parts = raw.split(",") if isinstance(raw, str) else list(raw or [])
    seen: set[str] = set()
    tags: list[str] = []
    for part in parts:
        tag = " ".join(str(part).strip().lstrip("#").split())[:TAG_LENGTH]
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            tags.append(tag)
    return tags[:MAX_TAGS]


class Folder(TenantModel):
    """A folder in a company's documents; folders can hold folders.

    Folders only organise files: moving a file between folders never changes
    the file, its record or its retention.

    Attributes:
        company: The company whose documents it organises.
        parent: The folder it sits in; None for a top-level folder.
        name: Folder name, unique among its siblings.
        tags: Labels for finding the folder, e.g. "2026", "tax".
        created_by: Who made it.
        created_at: When it was made.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="document_folders")
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.RESTRICT, related_name="children"
    )
    name = models.CharField(max_length=100)
    tags = ArrayField(models.CharField(max_length=TAG_LENGTH), default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                "company",
                "parent",
                Lower("name"),
                name="folder_unique_name",
                nulls_distinct=False,
            ),
        ]
        indexes = [GinIndex(fields=["tags"], name="folder_tags")]

    def __str__(self) -> str:
        """Return the folder name."""
        return self.name

    def ancestors(self) -> list[Folder]:
        """The folders above this one, top-level first.

        Returns:
            The path from the top-level folder down to (not including) this one.
        """
        chain: list[Folder] = []
        node = self.parent
        while node is not None and len(chain) <= MAX_FOLDER_DEPTH:
            chain.append(node)
            node = node.parent
        return list(reversed(chain))

    @property
    def path(self) -> str:
        """Full path for pickers, e.g. ``Tax / 2026 / VAT``."""
        return " / ".join([*(f.name for f in self.ancestors()), self.name])

    @property
    def depth(self) -> int:
        """1 for a top-level folder, 2 for a folder inside it, and so on."""
        return len(self.ancestors()) + 1

    def descendant_ids(self) -> list[int]:
        """Ids of this folder and every folder below it.

        Returns:
            Folder ids, this one first.
        """
        ids = [self.pk]
        frontier = [self.pk]
        while frontier:
            frontier = list(
                Folder.objects.filter(parent_id__in=frontier).values_list("pk", flat=True)
            )
            ids.extend(frontier)
        return ids


class Attachment(TenantModel):
    """A file kept as proof with a record (bill, expense, contact, company, ...).

    Attributes:
        company: Company that owns the record.
        content_type: Model of the record.
        object_id: Primary key of the record.
        record: The record itself (generic relation).
        file: The stored file.
        name: The file name as uploaded, for display and download.
        mime_type: Content type derived from the extension.
        size: Size in bytes.
        sha256: Hash of the content, to spot the same file twice and prove
            the file has not changed.
        note: Optional description, e.g. "Signed copy".
        uploaded_by: Who added it.
        uploaded_at: When it was added.
        retain_until: Last day of the legal retention period.
        removed_at: When it was removed from the record, if it was.
        removed_by: Who removed it.
        folder: Folder it is filed in, if any (only organises; can change).
        tags: Labels for finding it, e.g. "insurance", "2026" (can change).
        category: Document type within the record, e.g. "id_copy" for an
            employee; the record type lists the allowed values
            (:attr:`~ledgerax.attachments.registry.Target.categories`).
        reference: What a file generated by Ledgerax was made from, e.g.
            ``payslip:42``, so it can be withdrawn or replaced.
        generated: Filed by Ledgerax itself (a payslip or salary statement
            PDF), not uploaded by a person.
        process: Code of the process that produced a generated file, e.g.
            ``pay-run`` (see :mod:`ledgerax.processes.catalogue`); it decides
            where the file shows under Documents → By process.
        period: Period the generated file covers, sortable: ``2026-12``,
            ``2026-Q4`` or ``2026``.
        version: 1 for the first file made from a source (``reference``),
            2 for the next, and so on. Generating again never overwrites: it
            adds a version and withdraws the older one, which is kept.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="attachments")
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    object_id = models.PositiveBigIntegerField()
    record = GenericForeignKey("content_type", "object_id")
    file = models.FileField(upload_to=attachment_path, storage=attachment_storage, max_length=300)
    name = models.CharField(max_length=255)
    mime_type = models.CharField(max_length=100)
    size = models.PositiveBigIntegerField()
    sha256 = models.CharField(max_length=64)
    note = models.CharField(max_length=200, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    uploaded_at = models.DateTimeField(default=timezone.now)
    retain_until = models.DateField()
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    folder = models.ForeignKey(
        Folder, null=True, blank=True, on_delete=models.SET_NULL, related_name="attachments"
    )
    tags = ArrayField(models.CharField(max_length=TAG_LENGTH), default=list, blank=True)
    category = models.CharField(max_length=30, blank=True, default="", db_default="")
    reference = models.CharField(max_length=60, blank=True, default="", db_default="")
    generated = models.BooleanField(default=False, db_default=False)
    process = models.CharField(max_length=40, blank=True, default="", db_default="")
    period = models.CharField(max_length=20, blank=True, default="", db_default="")
    version = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at", "-pk"]
        indexes = [
            GinIndex(fields=["tags"], name="attachment_tags"),
            models.Index(fields=["content_type", "object_id"], name="attachment_target"),
            models.Index(fields=["company", "-uploaded_at"], name="attachment_company_recent"),
            models.Index(fields=["category"], name="attachment_category"),
            models.Index(fields=["company", "process", "period"], name="attachment_process"),
        ]

    def __str__(self) -> str:
        """Return the file name."""
        return self.name

    @property
    def is_removed(self) -> bool:
        """True once the attachment was removed from its record."""
        return self.removed_at is not None

    @property
    def target(self) -> Model | None:
        """The record this file is attached to, or None if it no longer exists."""
        return self.record  # type: ignore[no-any-return]

    @property
    def is_image(self) -> bool:
        """True for photos and scans saved as images."""
        return self.mime_type.startswith("image/")

    @property
    def is_pdf(self) -> bool:
        """True for PDF files."""
        return self.mime_type == "application/pdf"

    @property
    def extension(self) -> str:
        """Upper-case extension for the file badge, e.g. ``PDF``."""
        return PurePosixPath(self.name).suffix.lstrip(".").upper() or "FILE"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill in the account from the company and the retention end on first save.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if not self.account_id and self.company_id:
            self.account_id = self.company.account_id
        if self.retain_until is None:
            self.retain_until = retention_end(timezone.localdate(self.uploaded_at))
        super().save(*args, **kwargs)


class AttachmentComment(TenantModel):
    """A comment on a file, e.g. "Signed by both parties on 3 March".

    Comments are a conversation about the file; they never change it.

    Attributes:
        attachment: The file.
        author: Who wrote it.
        body: The text.
        created_at: When it was written.
    """

    attachment = models.ForeignKey(Attachment, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self) -> str:
        """Return the start of the comment."""
        return self.body[:50]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Fill in the account from the file.

        Args:
            *args: Passed to ``Model.save``.
            **kwargs: Passed to ``Model.save``.
        """
        if not self.account_id and self.attachment_id:
            self.account_id = self.attachment.account_id
        super().save(*args, **kwargs)
