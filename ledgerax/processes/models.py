"""The user's own process lists: "My processes" with nested folders.

Each user gets one root folder per account ("My processes", which they can
rename). Inside it they create folders and subfolders, and add any standard
process to one or more of them. A folder holds process *codes*, not copies:
the process keeps its status, dates and Start button, and removing it from a
folder never touches the standard catalogue. Processes that do not apply to
the active company are simply not shown.
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings
from django.db import models

from ledgerax.tenancy.models import TenantModel

#: Folders can nest this deep below the root ("My processes" itself is level 0).
MAX_DEPTH = 4


class ProcessFolder(TenantModel):
    """A folder in a user's own process list.

    Attributes:
        user: Whose list it is.
        parent: The folder it sits in; None for the root ("My processes").
        name: Folder name, e.g. "Month-end routine".
        position: Order among its siblings (lower first).
        created_at: When it was made.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="process_folders"
    )
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="children"
    )
    name = models.CharField(max_length=80)
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "pk"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["account", "user"],
                condition=models.Q(parent__isnull=True),
                name="processfolder_one_root",
            ),
        ]

    def __str__(self) -> str:
        """Return the folder name."""
        return self.name

    @property
    def is_root(self) -> bool:
        """True for the top folder ("My processes")."""
        return self.parent_id is None


class ProcessFolderItem(TenantModel):
    """A standard process placed in one of the user's folders.

    Attributes:
        folder: The folder.
        process_code: Code of the process (see :mod:`ledgerax.processes.catalogue`).
        position: Order within the folder (lower first).
    """

    folder = models.ForeignKey(ProcessFolder, on_delete=models.CASCADE, related_name="items")
    process_code = models.CharField(max_length=40)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "pk"]
        constraints: ClassVar = [
            models.UniqueConstraint(
                fields=["folder", "process_code"], name="processfolderitem_unique"
            ),
        ]

    def __str__(self) -> str:
        """Return the process code."""
        return self.process_code
