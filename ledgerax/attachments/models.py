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
from django.core.files.storage import Storage, storages
from django.db import models
from django.utils import timezone

from ledgerax.tenancy.models import Company, TenantModel

if TYPE_CHECKING:
    from django.db.models import Model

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

    class Meta:
        ordering = ["-uploaded_at", "-pk"]
        indexes = [
            models.Index(fields=["content_type", "object_id"], name="attachment_target"),
            models.Index(fields=["company", "-uploaded_at"], name="attachment_company_recent"),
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
