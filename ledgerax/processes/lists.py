"""The user's own process lists ("My processes"): folders, subfolders and their processes.

Every change is checked against the owner: a user only ever sees and changes
their own folders in the active account. Row-level security keeps accounts
apart on top of that.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from ledgerax.processes.catalogue import BY_CODE
from ledgerax.processes.models import MAX_DEPTH, ProcessFolder, ProcessFolderItem
from ledgerax.processes.services import ProcessRow
from ledgerax.tenancy.models import Account
from ledgerax.users.models import User

#: Name of a new user's root folder.
ROOT_NAME = "My processes"


def root_for(user: User, account: Account, *, create: bool = True) -> ProcessFolder:
    """The user's root folder in an account, made on first use.

    Args:
        user: The signed-in user.
        account: The active account.
        create: Save a new root when there is none; when False (a read-only
            "log in as" session) an unsaved, empty root is returned instead.

    Returns:
        The root folder.
    """
    root = ProcessFolder.objects.filter(account=account, user=user, parent=None).first()
    if root is None:
        root = ProcessFolder(account=account, user=user, name=ROOT_NAME)
        if create:
            root.save()
    return root


def owned(user: User, account: Account, pk: int) -> ProcessFolder:
    """Fetch one of the user's folders.

    Args:
        user: The signed-in user.
        account: The active account.
        pk: Folder id.

    Returns:
        The folder.

    Raises:
        ProcessFolder.DoesNotExist: When it is not theirs (or does not exist).
    """
    return ProcessFolder.objects.get(pk=pk, account=account, user=user)


def depth(folder: ProcessFolder) -> int:
    """How deep a folder sits: 0 for the root, 1 for a folder in it, and so on.

    Args:
        folder: The folder.

    Returns:
        The depth.
    """
    level, node = 0, folder
    while node.parent_id is not None and level <= MAX_DEPTH + 1:
        node = node.parent  # type: ignore[assignment]
        level += 1
    return level


def _clean_name(name: str) -> str:
    """Trim a folder name and refuse an empty one.

    Args:
        name: As typed.

    Returns:
        The name.

    Raises:
        ValidationError: When it is empty.
    """
    name = " ".join((name or "").split())[:80]
    if not name:
        raise ValidationError("Give the folder a name.")
    return name


def create_folder(parent: ProcessFolder, name: str) -> ProcessFolder:
    """Make a folder inside another one, at the end.

    Args:
        parent: The folder it goes in (the root or one of the user's folders).
        name: Its name.

    Returns:
        The new folder.

    Raises:
        ValidationError: For an empty name or a folder nested too deep.
    """
    if depth(parent) >= MAX_DEPTH:
        raise ValidationError(f"Folders can nest {MAX_DEPTH} levels deep.")
    last = parent.children.aggregate(m=Max("position"))["m"]
    return ProcessFolder.objects.create(
        account_id=parent.account_id,
        user_id=parent.user_id,
        parent=parent,
        name=_clean_name(name),
        position=(last or 0) + 1,
    )


def rename(folder: ProcessFolder, name: str) -> None:
    """Rename a folder, the root included.

    Args:
        folder: The folder.
        name: The new name.
    """
    folder.name = _clean_name(name)
    folder.save(update_fields=["name"])


def delete(folder: ProcessFolder) -> None:
    """Delete a folder with its subfolders. The processes themselves stay in the catalogue.

    Args:
        folder: The folder.

    Raises:
        ValidationError: For the root.
    """
    if folder.is_root:
        raise ValidationError("The top folder can be renamed, not deleted.")
    folder.delete()


def _swap(items: list, index: int, step: int) -> list:
    """Move one element of a list up or down by one.

    Args:
        items: The ordered elements.
        index: Position of the element to move.
        step: -1 (up) or 1 (down).

    Returns:
        The new order.
    """
    other = index + step
    if 0 <= other < len(items):
        items[index], items[other] = items[other], items[index]
    return items


def move_folder(folder: ProcessFolder, step: int) -> None:
    """Move a folder one place up or down among its siblings.

    Args:
        folder: The folder.
        step: -1 (up) or 1 (down).
    """
    if folder.is_root:
        return
    siblings = list(ProcessFolder.objects.filter(parent_id=folder.parent_id))
    order = _swap(siblings, [f.pk for f in siblings].index(folder.pk), step)
    with transaction.atomic():
        for pos, f in enumerate(order, start=1):
            if f.position != pos:
                ProcessFolder.objects.filter(pk=f.pk).update(position=pos)


def add_process(folder: ProcessFolder, code: str) -> bool:
    """Put a standard process in a folder (at the end).

    Args:
        folder: The folder.
        code: Process code.

    Returns:
        True when it was added, False when it was there already.

    Raises:
        ValidationError: For an unknown process.
    """
    if code not in BY_CODE:
        raise ValidationError("Unknown process.")
    if folder.items.filter(process_code=code).exists():
        return False
    last = folder.items.aggregate(m=Max("position"))["m"]
    ProcessFolderItem.objects.create(
        account_id=folder.account_id, folder=folder, process_code=code, position=(last or 0) + 1
    )
    return True


def place(user: User, account: Account, code: str, folder_ids: set[int]) -> tuple[int, int]:
    """Make a process sit in exactly the chosen folders of the user.

    Args:
        user: The signed-in user.
        account: The active account.
        code: Process code.
        folder_ids: Folders it should be in; it is taken out of the others.

    Returns:
        ``(added, removed)`` counts.
    """
    if code not in BY_CODE:
        raise ValidationError("Unknown process.")
    folders = {
        f.pk: f
        for f in ProcessFolder.objects.filter(account=account, user=user, parent__isnull=False)
    }
    added = removed = 0
    with transaction.atomic():
        for pk, f in folders.items():
            if pk in folder_ids:
                added += add_process(f, code)
            else:
                removed += f.items.filter(process_code=code).delete()[0]
    return added, removed


def move_item(item: ProcessFolderItem, step: int) -> None:
    """Move a process one place up or down in its folder.

    Args:
        item: The folder entry.
        step: -1 (up) or 1 (down).
    """
    items = list(item.folder.items.all())
    order = _swap(items, [i.pk for i in items].index(item.pk), step)
    with transaction.atomic():
        for pos, i in enumerate(order, start=1):
            if i.position != pos:
                ProcessFolderItem.objects.filter(pk=i.pk).update(position=pos)


@dataclass
class Node:
    """A folder of the user's list, ready for the side panel.

    Attributes:
        folder: The folder.
        children: Its subfolders, in order.
        rows: Its processes that apply to the active company, in order.
        items: Its folder entries, matching ``rows``.
        hidden: Entries for processes that don't apply to this company.
        level: 0 for the root.
    """

    folder: ProcessFolder
    children: list[Node] = field(default_factory=list)
    rows: list[ProcessRow] = field(default_factory=list)
    items: list[ProcessFolderItem] = field(default_factory=list)
    hidden: int = 0
    level: int = 0

    @property
    def entries(self) -> list[tuple[ProcessFolderItem, ProcessRow]]:
        """Folder entries with their process rows, for the folder screen."""
        return list(zip(self.items, self.rows, strict=True))

    def all_rows(self) -> list[ProcessRow]:
        """Processes in this folder and every subfolder, without duplicates."""
        seen: dict[str, ProcessRow] = {r.process.code: r for r in self.rows}
        for child in self.children:
            for r in child.all_rows():
                seen.setdefault(r.process.code, r)
        return list(seen.values())

    @property
    def key(self) -> str:
        """Its folder key on the Processes page (``?folder=my-12``)."""
        return f"my-{self.folder.pk}"

    @property
    def due(self) -> int:
        """Processes in here (and below) that need action."""
        return sum(1 for r in self.all_rows() if r.needs_action)

    @property
    def count(self) -> int:
        """Processes in here (and below)."""
        return len(self.all_rows())

    @property
    def can_nest(self) -> bool:
        """Whether a subfolder may be made inside it."""
        return self.level < MAX_DEPTH

    def find(self, pk: int) -> Node | None:
        """Find a folder in this tree.

        Args:
            pk: Folder id.

        Returns:
            Its node, or None.
        """
        if self.folder.pk == pk:
            return self
        for child in self.children:
            hit = child.find(pk)
            if hit:
                return hit
        return None

    def path(self, pk: int) -> list[Node]:
        """The nodes from the root down to a folder.

        Args:
            pk: Folder id.

        Returns:
            The path, root first; empty when not in this tree.
        """
        if self.folder.pk == pk:
            return [self]
        for child in self.children:
            sub = child.path(pk)
            if sub:
                return [self, *sub]
        return []

    def flat(self) -> list[Node]:
        """Every folder below the root, depth first (for the "Add to" picker)."""
        out: list[Node] = []
        for child in self.children:
            out.append(child)
            out += child.flat()
        return out


def build_tree(root: ProcessFolder, rows: dict[str, ProcessRow]) -> Node:
    """Load the user's whole list in two queries and attach the process rows.

    Args:
        root: The user's root folder.
        rows: The active company's process rows by code (from the board).

    Returns:
        The root node.
    """
    if root.pk is None:
        return Node(root)
    folders = list(ProcessFolder.objects.filter(account_id=root.account_id, user_id=root.user_id))
    items = list(ProcessFolderItem.objects.filter(folder__in=folders))
    by_parent: dict[int | None, list[ProcessFolder]] = {}
    for f in folders:
        by_parent.setdefault(f.parent_id, []).append(f)
    by_folder: dict[int, list[ProcessFolderItem]] = {}
    for i in sorted(items, key=lambda i: (i.position, i.pk)):
        by_folder.setdefault(i.folder_id, []).append(i)

    def grow(folder: ProcessFolder, level: int) -> Node:
        """Build one node and its children."""
        node = Node(folder, level=level)
        for item in by_folder.get(folder.pk, []):
            row = rows.get(item.process_code)
            if row is None:
                node.hidden += 1
            else:
                node.items.append(item)
                node.rows.append(row)
        kids = sorted(by_parent.get(folder.pk, []), key=lambda f: (f.position, f.pk))
        node.children = [grow(k, level + 1) for k in kids]
        return node

    return grow(root, 0)
