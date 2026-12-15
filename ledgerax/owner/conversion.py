"""Moving a sole proprietorship or partnership into a BV.

The business can move into a BV with retroactive effect from a chosen date,
usually 1 January, if the Belastingdienst knows in time:

* **tax-neutral** (geruisloze inbreng): the hidden reserves and goodwill move
  without tax. The intention (intentieverklaring or voorovereenkomst) must
  reach the Belastingdienst within 9 months of the date, and the notary
  must incorporate the BV within 15 months (for 1 January: before 1 October
  and by 31 March of the next year). The BV must be newly incorporated by
  the entrepreneur, who gets the shares in return.
* **with tax settlement** (ruisende inbreng): the owner pays income tax on
  the hidden reserves now. The intention within 3 months, the deed within 9
  (for 1 January: before 1 April and by 30 September).

From the move date the profit is the BV's. Ledgerax carries the balance
sheet over: one entry in the eenmanszaak transfers every asset and debt
against the owner's capital, and one opening entry in the BV takes them on,
with the net assets as share capital and share premium (agio).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ledgerax.books.chart import ensure_chart, system_account
from ledgerax.books.models import JournalEntry, JournalLine, LedgerAccount
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.year_end import add_months
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.owner.models import BvConversion
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

T = LedgerAccount.Type
#: Legal forms that can take over the business.
BV_FORMS = (Company.LegalForm.BV, Company.LegalForm.HOLDING_BV)


@dataclass(frozen=True)
class Step:
    """One step of the move, with its deadline.

    Attributes:
        title: What to do.
        detail: Why, in plain words.
        due: Deadline, if there is one.
        done: True when Ledgerax sees it done.
    """

    title: str
    detail: str
    due: dt.date | None
    done: bool


def deadlines(conv: BvConversion) -> tuple[dt.date, dt.date]:
    """Last day for the intention statement and for the notary deed.

    Args:
        conv: The move.

    Returns:
        ``(intent due, deed due)``.
    """
    day = conv.conversion_date
    months = (9, 15) if conv.method == BvConversion.Method.NEUTRAL else (3, 9)
    one = dt.timedelta(days=1)
    return add_months(day, months[0]) - one, add_months(day, months[1]) - one


def steps(conv: BvConversion) -> list[Step]:
    """The checklist of the move, in order.

    Args:
        conv: The move.

    Returns:
        The steps with deadlines and what is done.
    """
    intent_due, deed_due = deadlines(conv)
    neutral = conv.method == BvConversion.Method.NEUTRAL
    year_before = conv.conversion_date.year - 1
    return [
        Step(
            "Send the intention statement to the Belastingdienst",
            "An intentieverklaring or voorovereenkomst with the geleideformulier. Without it "
            "the move can't date back."
            + (" Ask for the tax-neutral move (geruisloze inbreng)." if neutral else ""),
            intent_due,
            bool(conv.intent_filed_on),
        ),
        Step(
            "Make an opening balance sheet on the move date",
            "Close the books up to the day before; the balance sheet below is the starting "
            "point for the notary and the accountant's statement on the contribution.",
            None,
            conv.is_carried,
        ),
        Step(
            "Have the notary incorporate the BV",
            "The deed of incorporation, with the business contributed against the shares. "
            "A new BV for a tax-neutral move.",
            deed_due,
            bool(conv.deed_signed_on),
        ),
        Step(
            "Register the BV and its VAT number",
            "The KvK registers the BV; the Belastingdienst sends a new VAT number and ends the "
            "eenmanszaak's after its last VAT return.",
            None,
            False,
        ),
        Step(
            "Move contracts, bank account and insurance",
            "Clients, suppliers, lease and insurance (professional liability) go to the BV's "
            "name; open a business bank account for the BV.",
            None,
            False,
        ),
        Step(
            "Put the director on the payroll",
            "As director-shareholder (DGA) you take a customary salary from the BV.",
            None,
            False,
        ),
        Step(
            f"File the last income tax return of the eenmanszaak ({year_before})",
            "The last year with profit from business. "
            + (
                "With a tax-neutral move there is no tax on the hidden reserves."
                if neutral
                else "Include the gain on the hidden reserves and goodwill (stakingswinst)."
            ),
            dt.date(conv.conversion_date.year, 5, 1),
            False,
        ),
    ]


@dataclass(frozen=True)
class BalanceRow:
    """One account of the balance sheet that moves.

    Attributes:
        account: The eenmanszaak's account.
        balance: Debit-minus-credit on the day before the move.
    """

    account: LedgerAccount
    balance: Decimal

    @property
    def amount(self) -> Decimal:
        """The balance without its sign."""
        return abs(self.balance)

    @property
    def is_asset(self) -> bool:
        """True for an asset."""
        return self.account.type == T.ASSET


def opening_balance(conv: BvConversion) -> list[BalanceRow]:
    """Assets and debts of the business on the day before the move.

    Args:
        conv: The move.

    Returns:
        Accounts with a balance, by code; equity accounts are left out
        (the net assets become the BV's equity).
    """
    rows = (
        JournalLine.objects.filter(
            entry__company=conv.company,
            entry__date__lt=conv.conversion_date,
            ledger_account__type__in=(T.ASSET, T.LIABILITY),
        )
        .values("ledger_account")
        .annotate(d=Coalesce(Sum("debit"), ZERO), c=Coalesce(Sum("credit"), ZERO))
    )
    balances = {r["ledger_account"]: r["d"] - r["c"] for r in rows if r["d"] != r["c"]}
    accounts = LedgerAccount.objects.in_bulk(list(balances))
    return [
        BalanceRow(accounts[pk], bal)
        for pk, bal in sorted(balances.items(), key=lambda kv: accounts[kv[0]].code)
    ]


def net_assets(rows: list[BalanceRow]) -> Decimal:
    """Assets minus debts.

    Args:
        rows: The opening balance.

    Returns:
        The net assets (equity) that move.
    """
    return sum((r.balance for r in rows), ZERO)


def later_entries(conv: BvConversion) -> int:
    """Entries in the eenmanszaak dated on or after the move date (other than the move).

    With a move that dates back, these belong to the BV.

    Args:
        conv: The move.

    Returns:
        How many there are.
    """
    qs = JournalEntry.objects.filter(company=conv.company, date__gte=conv.conversion_date).exclude(
        source__in=(JournalEntry.Source.CONVERSION, JournalEntry.Source.REVERSAL)
    )
    return qs.count()


def _line(account: LedgerAccount, amount: Decimal, text: str) -> Line:
    """A debit line for a positive amount, a credit line for a negative one.

    Args:
        account: The account.
        amount: Debit-positive amount.
        text: Line text.

    Returns:
        The line.
    """
    if amount >= 0:
        return Line(account, debit=amount, description=text)
    return Line(account, credit=-amount, description=text)


def _target_account(target: Company, source: LedgerAccount) -> LedgerAccount:
    """The BV's account that matches an eenmanszaak account, created when missing.

    Args:
        target: The BV.
        source: The eenmanszaak's account.

    Returns:
        The account with the same role, or else the same number.
    """
    if source.system_key:
        found = LedgerAccount.objects.filter(company=target, system_key=source.system_key).first()
        if found:
            return found
    found = LedgerAccount.objects.filter(company=target, code=source.code).first()
    if found:
        return found
    return LedgerAccount.objects.create(
        account_id=target.account_id,
        company=target,
        code=source.code,
        name=source.name,
        type=source.type,
        default_vat_code=source.default_vat_code,
    )


def carry_over(conv: BvConversion, user: User | None = None) -> JournalEntry:
    """Book the move: transfer out of the eenmanszaak and the BV's opening entry.

    Args:
        conv: The move, with a BV chosen.
        user: Who books it.

    Returns:
        The BV's opening entry.

    Raises:
        PostingError: If there is no BV, it was carried over already, there
            is nothing to move, or the net assets are below the share capital.
    """
    target = conv.target
    if conv.is_carried:
        raise PostingError("The opening balance is carried over already. Undo it to redo it.")
    if target is None or target.account_id != conv.company.account_id:
        raise PostingError("Choose the BV that takes over the business first.")
    if target.legal_form not in BV_FORMS:
        raise PostingError(f"{target} is not a BV.")
    rows = opening_balance(conv)
    if not rows:
        raise PostingError("The business has no balance sheet to move yet.")
    net = net_assets(rows)
    if net < conv.share_capital:
        raise PostingError(
            f"The net assets ({net}) are below the share capital ({conv.share_capital}). "
            "Lower the share capital or pay in the difference first."
        )
    source = conv.company
    ensure_chart(target)
    day = conv.conversion_date
    text = f"Business moved into {target}"
    with transaction.atomic():
        out_lines = [_line(r.account, -r.balance, text) for r in rows]
        out_lines.append(_line(system_account(source, "owner_capital"), net, text))
        source_entry = post_entry(
            source,
            day,
            f"Business moved into {target} on {day:%d-%m-%Y}",
            out_lines,
            source=JournalEntry.Source.CONVERSION,
            reference="BV",
            user=user,
        )
        text_in = f"Contributed by {source}"
        in_lines = [_line(_target_account(target, r.account), r.balance, text_in) for r in rows]
        in_lines.append(
            Line(
                system_account(target, "share_capital"),
                credit=conv.share_capital,
                description=text_in,
            )
        )
        premium = net - conv.share_capital
        if premium:
            in_lines.append(
                Line(system_account(target, "share_premium"), credit=premium, description=text_in)
            )
        target_entry = post_entry(
            target,
            day,
            f"Opening balance: business of {source} contributed",
            in_lines,
            source=JournalEntry.Source.OPENING,
            reference="BV",
            user=user,
        )
        conv.source_entry, conv.target_entry = source_entry, target_entry
        conv.carried_at, conv.carried_by = timezone.now(), user
        conv.save(update_fields=["source_entry", "target_entry", "carried_at", "carried_by"])
        audit.record("conversion.carry", obj=conv, summary=f"{text}: net assets {net}")
    return target_entry


def undo_carry_over(conv: BvConversion, user: User | None = None) -> None:
    """Reverse both entries of the move.

    Args:
        conv: A carried-over move.
        user: Who undoes it.

    Raises:
        PostingError: If nothing was carried over or a year is closed.
    """
    if not conv.is_carried:
        raise PostingError("Nothing is carried over yet.")
    with transaction.atomic():
        source_entry, target_entry = conv.source_entry, conv.target_entry
        conv.source_entry = conv.target_entry = None
        conv.carried_at, conv.carried_by = None, None
        conv.save(update_fields=["source_entry", "target_entry", "carried_at", "carried_by"])
        for entry in (target_entry, source_entry):
            if entry is not None:
                reverse_entry(entry, user=user, description=f"Undo: {entry.description}")
        audit.record("conversion.undo", obj=conv, summary=f"Undid {conv}")
