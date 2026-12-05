"""The group structure: companies arranged as a tree under their parents.

Companies are linked by :attr:`ledgerax.tenancy.models.Company.parent` (the
holding that owns them) and :attr:`~ledgerax.tenancy.models.Company.ownership_percentage`.
This module turns the companies a user can see into trees, one per topmost
parent, with each company's key figures attached for the popup on the group
structure screen.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal

from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company
from ledgerax.web.figures import CompanySnapshot, company_snapshot


@dataclass
class GroupNode:
    """One company in the tree.

    Attributes:
        snapshot: The company with its key figures and open items.
        children: Subsidiaries the user can see, by name.
        depth: 0 for a topmost parent, 1 for its subsidiaries, and so on.
        parent: The parent company if the user may see it, else None (so the
            screen never names a company the user has no access to).
    """

    snapshot: CompanySnapshot
    children: list[GroupNode] = field(default_factory=list)
    depth: int = 0
    parent: Company | None = None

    @property
    def company(self) -> Company:
        """The company of this node."""
        return self.snapshot.company

    def walk(self) -> Iterable[GroupNode]:
        """Yield this node and every node below it, parents first.

        Yields:
            The nodes in depth-first order.
        """
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass(frozen=True)
class GroupTotals:
    """Simple sums over every company shown (no consolidation or eliminations).

    Attributes:
        companies: Number of companies.
        receivable: Sum of open receivables.
        payable: Sum of open payables.
        vat_payable: Sum of VAT to pay for the current quarter.
        open_items: Number of open items.
    """

    companies: int = 0
    receivable: Decimal = ZERO
    payable: Decimal = ZERO
    vat_payable: Decimal = ZERO
    open_items: int = 0


def build_tree(companies: Iterable[Company], today: dt.date) -> list[GroupNode]:
    """Arrange companies under their parents, one tree per topmost parent.

    A company whose parent is not in ``companies`` (for example because the
    user has no access to the parent) becomes the top of its own tree, so a
    user never sees a company they may not open.

    Args:
        companies: The companies to show, all in one account.
        today: Local date for the key figures.

    Returns:
        The top-level nodes ordered by name, each with its subtree.
    """
    by_id = {c.pk: GroupNode(company_snapshot(c, today)) for c in companies}
    roots: list[GroupNode] = []
    for node in by_id.values():
        parent = by_id.get(node.company.parent_id) if node.company.parent_id else None
        if parent is None:
            roots.append(node)
        else:
            parent.children.append(node)
            node.parent = parent.company
    roots.sort(key=lambda n: n.company.name)

    def settle(node: GroupNode, depth: int) -> None:
        """Set depths and sort children by name.

        Args:
            node: The node to settle.
            depth: Its depth.
        """
        node.depth = depth
        node.children.sort(key=lambda n: n.company.name)
        for child in node.children:
            settle(child, depth + 1)

    for root in roots:
        settle(root, 0)
    return roots


def totals(roots: list[GroupNode]) -> GroupTotals:
    """Add up the figures of every company in the trees.

    Args:
        roots: Output of :func:`build_tree`.

    Returns:
        The totals.
    """
    nodes = [n for root in roots for n in root.walk()]
    return GroupTotals(
        companies=len(nodes),
        receivable=sum((n.snapshot.receivable for n in nodes), ZERO),
        payable=sum((n.snapshot.payable for n in nodes), ZERO),
        vat_payable=sum((n.snapshot.vat_payable for n in nodes), ZERO),
        open_items=sum(len(n.snapshot.open_items) for n in nodes),
    )
