"""The quarterly Dutch VAT return (btw-aangifte): figures, finalising and filing.

The figures come from the ledger (:func:`ledgerax.books.reports.vat_summary`).
Finalising a quarter freezes them, posts a settlement entry that moves the
quarter's VAT balances to the VAT settlement account (so the later payment
to the Belastingdienst clears that one account) and locks the quarter: VAT
posted later for a date in it is reported in the next open quarter.

The return form asks for whole euros and allows rounding in your favour:
turnover and VAT payable are rounded down, input VAT (5b) up. The few cents
of difference are booked to the rounding account in the settlement entry.

Filing itself happens in Mijn Belastingdienst Zakelijk until direct
submission (SBR/Digipoort) arrives; the user then marks the quarter filed.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, JournalLine, VatCorrection, VatPeriod, VatUnity
from ledgerax.books.posting import Line, PostingError, period_for, post_entry, reverse_entry
from ledgerax.books.reports import _SUM_ZERO, BOX_LABELS, vat_lines, vat_summary
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Boxes of the return form in order. 5a, 5c and 5g are totals.
FORM_BOXES = ("1a", "1b", "1c", "1d", "1e", "2a", "3a", "3b", "3c", "4a", "4b")
#: Boxes that have no VAT column on the form.
NO_VAT_BOXES = frozenset({"1e", "3a", "3b", "3c"})
#: Labels of boxes Ledgerax does not fill (yet) but the form shows.
EXTRA_LABELS = {
    "1d": "Private use (privégebruik)",
    "3c": "Installation and distance sales within the EU",
    "5a": "VAT due (subtotal of 1a to 4b)",
    "5c": "Subtotal (5a minus 5b)",
    "5g": "Total to pay or reclaim",
}
#: System accounts that hold VAT and are cleared by the settlement entry.
VAT_ACCOUNTS = ("vat_high", "vat_low", "vat_other", "vat_reverse", "vat_input")
#: Late VAT corrections above this amount need a supplementary return (suppletie).
SUPPLETIE_THRESHOLD = Decimal(1000)

ONE = Decimal(1)


def form_amount(amount: Decimal, *, up: bool = False) -> Decimal:
    """Round to whole euros in the taxpayer's favour.

    Args:
        amount: An amount in cents.
        up: Round away from zero (for deductible input VAT) instead of
            towards zero (for turnover and VAT due).

    Returns:
        A whole-euro Decimal.
    """
    return amount.quantize(ONE, rounding=ROUND_UP if up else ROUND_DOWN)


@dataclass(frozen=True)
class ReturnRow:
    """One row of the return form.

    Attributes:
        box: Box number, e.g. ``1a`` or ``5g``.
        label: What the box holds.
        turnover: Turnover in cents (``None`` for boxes without turnover).
        vat: VAT in cents (``None`` for boxes without VAT).
        form_turnover: Turnover in whole euros as entered on the form.
        form_vat: VAT in whole euros as entered on the form.
        is_total: True for the subtotal and total rows (5a, 5c, 5g).
    """

    box: str
    label: str
    turnover: Decimal | None
    vat: Decimal | None
    form_turnover: Decimal | None
    form_vat: Decimal | None
    is_total: bool = False


@dataclass
class VatReturn:
    """A VAT return for one quarter of one company, or of a VAT unity.

    Attributes:
        rows: Form rows 1a to 5g.
        payable: VAT to pay in cents (negative = refund).
        form_payable: VAT to pay in whole euros as on the form (box 5g).
        late_entries: Postings dated in an earlier quarter that are reported
            here because that quarter was already final.
        late_vat: Net VAT of those postings.
    """

    rows: list[ReturnRow]
    payable: Decimal
    form_payable: Decimal
    late_entries: list[JournalEntry] = field(default_factory=list)
    late_vat: Decimal = ZERO

    @property
    def needs_suppletie(self) -> bool:
        """True if late corrections exceed EUR 1,000 VAT (file a supplementary return)."""
        return abs(self.late_vat) > SUPPLETIE_THRESHOLD

    @property
    def is_empty(self) -> bool:
        """True if nothing was reported in the quarter."""
        return not any((r.turnover or r.vat) for r in self.rows)


def build_form(
    turnover: dict[str, Decimal], vat: dict[str, Decimal], input_vat: Decimal
) -> VatReturn:
    """Turn box totals into form rows with whole-euro figures.

    Args:
        turnover: Turnover per box, in cents.
        vat: VAT per box (1a to 4b), in cents.
        input_vat: Deductible input VAT (5b), in cents.

    Returns:
        The return (without late entries).
    """
    rows: list[ReturnRow] = []
    due = ZERO
    form_due = Decimal(0)
    for box in FORM_BOXES:
        t = turnover.get(box, ZERO)
        v = None if box in NO_VAT_BOXES else vat.get(box, ZERO)
        fv = None if v is None else form_amount(v)
        rows.append(
            ReturnRow(
                box,
                BOX_LABELS.get(box) or EXTRA_LABELS[box],
                t,
                v,
                form_amount(t),
                fv,
            )
        )
        due += v or ZERO
        form_due += fv if fv is not None else 0
    form_input = form_amount(input_vat, up=True)
    payable = due - input_vat
    form_payable = form_due - form_input
    rows += [
        ReturnRow("5a", EXTRA_LABELS["5a"], None, due, None, form_due, True),
        ReturnRow("5b", BOX_LABELS["5b"], None, input_vat, None, form_input),
        ReturnRow("5c", EXTRA_LABELS["5c"], None, payable, None, form_payable, True),
        ReturnRow("5g", EXTRA_LABELS["5g"], None, payable, None, form_payable, True),
    ]
    return VatReturn(rows, payable, form_payable)


def form_figures(ret: VatReturn) -> list[dict[str, str | None]]:
    """The form's whole-euro figures per box, as stored when a return is final.

    Args:
        ret: The return.

    Returns:
        One ``{"box", "turnover", "vat"}`` per form row, amounts as strings.
    """
    return [
        {
            "box": r.box,
            "turnover": None if r.form_turnover is None else str(r.form_turnover),
            "vat": None if r.form_vat is None else str(r.form_vat),
        }
        for r in ret.rows
    ]


def box_totals(period: VatPeriod) -> tuple[dict[str, Decimal], dict[str, Decimal], Decimal]:
    """Turnover and VAT per box of one company's quarter, from the ledger.

    Args:
        period: The VAT quarter.

    Returns:
        ``(turnover per box, VAT per box, input VAT)`` in cents.
    """
    boxes, _ = vat_summary(period)
    turnover = {b.box: b.turnover for b in boxes if b.box != "5b"}
    vat = {b.box: b.vat for b in boxes if b.box != "5b"}
    input_vat = next((b.vat for b in boxes if b.box == "5b"), ZERO)
    return turnover, vat, input_vat


def _late(period: VatPeriod) -> tuple[list[JournalEntry], Decimal]:
    """Postings dated before the quarter but reported in it, with their net VAT.

    Args:
        period: The VAT quarter.

    Returns:
        ``(entries, net VAT payable)``.
    """
    entries = list(
        JournalEntry.objects.filter(vat_period=period, date__lt=period.start)
        .filter(lines__vat_code__gt="")
        .exclude(vat_correction_link__correction__route=VatCorrection.Route.SUPPLETIE)
        .distinct()
        .order_by("date", "id")
    )
    if not entries:
        return [], ZERO
    agg = JournalLine.objects.filter(
        entry__in=entries, ledger_account__system_key__in=VAT_ACCOUNTS
    ).aggregate(d=_SUM_ZERO[0], c=_SUM_ZERO[1])
    return entries, agg["c"] - agg["d"]


def build_return(period: VatPeriod) -> VatReturn:
    """Work out the VAT return of one company's quarter from its ledger.

    Args:
        period: A saved VAT quarter.

    Returns:
        The return with whole-euro form figures and any late corrections.
    """
    ret = build_form(*box_totals(period))
    ret.late_entries, ret.late_vat = _late(period)
    return ret


def vat_balances(lines: QuerySet[JournalLine]) -> dict[str, Decimal]:
    """Debit-minus-credit balance of each VAT account within VAT-coded lines.

    Args:
        lines: Journal lines with a VAT code.

    Returns:
        ``{system key: balance}`` for VAT accounts with a balance.
    """
    rows = (
        lines.filter(ledger_account__system_key__in=VAT_ACCOUNTS)
        .values("ledger_account__system_key")
        .annotate(d=_SUM_ZERO[0], c=_SUM_ZERO[1])
    )
    out = {r["ledger_account__system_key"]: r["d"] - r["c"] for r in rows}
    return {k: v for k, v in out.items() if v}


def open_earlier_periods(period: VatPeriod) -> list[VatPeriod]:
    """Earlier quarters of the same company that are still open and have VAT postings.

    Returns must be finalised in order, so late postings always land in a
    later quarter. A quarter under the small business scheme (KOR) only counts
    when it holds something to declare: normally it has no return at all.

    Args:
        period: The VAT quarter about to be finalised.

    Returns:
        The open earlier quarters, oldest first.
    """
    from ledgerax.vatschemes.kor import duty_quarters
    from ledgerax.vatschemes.status import VS, scheme_of, status_from

    found = list(
        VatPeriod.objects.filter(company=period.company, status=VatPeriod.Status.OPEN)
        .filter(Q(year__lt=period.year) | Q(year=period.year, quarter__lt=period.quarter))
        .filter(entries__lines__vat_code__gt="")
        .distinct()
        .order_by("year", "quarter")
    )
    scheme = scheme_of(period.company)
    exempt = [
        p
        for p in found
        if all(status_from(period.company, scheme, d) == VS.KOR for d in (p.start, p.end))
    ]
    if not exempt:
        return found
    duties = duty_quarters(period.company, scheme)
    return [p for p in found if p not in exempt or (p.year, p.quarter) in duties]


def check_can_finalise(period: VatPeriod) -> None:
    """Raise if a quarter can't be finalised now.

    Args:
        period: The VAT quarter.

    Raises:
        PostingError: If it is already final, hasn't ended yet, or an
            earlier quarter with VAT postings is still open, or large
            corrections of earlier quarters have no route yet.
    """
    if not period.is_open:
        raise PostingError(f"{period} is already {period.get_status_display().lower()}.")
    if not period.has_ended:
        raise PostingError(f"{period} runs until {period.end:%d-%m-%Y}; finalise it after that.")
    earlier = open_earlier_periods(period)
    if earlier:
        raise PostingError(f"Finalise {earlier[0]} first: returns are finalised in order.")
    from ledgerax.books.vat_correction import undecided_for

    undecided = undecided_for(period)
    if undecided:
        raise PostingError(
            f"The VAT corrections of {', '.join(str(c.period) for c in undecided)} are above "
            "€ 1.000. Choose how to declare them in the Suppletie helper first."
        )


def settle_vat(
    company: Company,
    date: dt.date,
    balances: dict[str, Decimal],
    settle: Decimal,
    *,
    label: str,
    reference: str,
    user: User | None = None,
) -> JournalEntry | None:
    """Move VAT balances to the VAT settlement account.

    Args:
        company: Whose books.
        date: Booking date.
        balances: Debit-minus-credit per VAT account, from :func:`vat_balances`.
        settle: Whole-euro amount to pay (negative for a refund). The
            difference with the balances goes to the rounding account.
        label: What is settled, e.g. "VAT return Q3 2026".
        reference: Reference of the entry.
        user: Who posts it.

    Returns:
        The entry, or None when there is nothing to move.
    """
    if not balances and not settle:
        return None
    lines = [
        Line(system_account(company, key), debit=-bal, description=label)
        for key, bal in balances.items()
    ]
    cents = -sum(balances.values(), ZERO)  # credit-positive: VAT owed
    lines.append(Line(system_account(company, "vat_settlement"), credit=settle, description=label))
    if cents != settle:
        lines.append(
            Line(
                system_account(company, "rounding"),
                credit=cents - settle,
                description=f"Rounding {label}",
            )
        )
    return post_entry(
        company,
        date,
        f"{label}: to settlement account",
        lines,
        source=JournalEntry.Source.VAT,
        reference=reference,
        user=user,
    )


def _finalise(period: VatPeriod, ret: VatReturn, settle: Decimal, user: User | None) -> VatPeriod:
    """Post the settlement entry and lock a quarter.

    Args:
        period: An open, ended quarter.
        ret: Its return.
        settle: Amount to credit to the VAT settlement account (the amount
            to pay; negative for a refund). The difference with the VAT
            balances in cents goes to the rounding account.
        user: Who finalises.

    Returns:
        The locked quarter.
    """
    entry = settle_vat(
        period.company,
        period.end,
        vat_balances(vat_lines(period)),
        settle,
        label=f"VAT return {period}",
        reference=f"VAT {period}",
        user=user,
    )
    period.status = VatPeriod.Status.LOCKED
    period.settlement_entry = entry
    period.payable = settle
    period.figures = {
        "boxes": form_figures(ret),
        "payable": str(ret.form_payable),
        "payable_cents": str(ret.payable),
        "late_vat": str(ret.late_vat),
    }
    period.finalised_at = timezone.now()
    period.finalised_by = user
    period.save(
        update_fields=[
            "status",
            "settlement_entry",
            "payable",
            "figures",
            "finalised_at",
            "finalised_by",
        ]
    )
    audit.record(
        "vat.finalise",
        obj=period,
        summary=f"Finalised VAT return {period} of {period.company}: {settle} to pay",
        changes={"payable": str(settle)},
    )
    return period


def finalise_period(period: VatPeriod, user: User | None = None) -> VatPeriod:
    """Finalise one company's VAT return for a quarter.

    Args:
        period: An open quarter that has ended.
        user: Who finalises it.

    Returns:
        The locked quarter, with ``payable`` in whole euros.

    Raises:
        PostingError: See :func:`check_can_finalise`; also if the company is
            in a VAT unity (finalise the unity's combined return instead).
    """
    if unity_of(period.company) is not None:
        raise PostingError(
            f"{period.company} is part of a VAT unity: finalise the combined return."
        )
    with transaction.atomic():
        period = VatPeriod.objects.select_for_update().get(pk=period.pk)
        check_can_finalise(period)
        ret = build_return(period)
        return _finalise(period, ret, ret.form_payable, user)


def reopen_period(period: VatPeriod, user: User | None = None) -> VatPeriod:
    """Undo finalising: reverse the settlement entry and open the quarter again.

    Only possible before the return is marked filed, while no later quarter
    is final and no bank payment is linked to it.

    Args:
        period: A locked quarter.
        user: Who reopens it.

    Returns:
        The open quarter.

    Raises:
        PostingError: If it can't be reopened.
    """
    if period.status != VatPeriod.Status.LOCKED:
        raise PostingError("Only a finalised return that is not filed yet can be reopened.")
    later_final = (
        VatPeriod.objects.filter(company=period.company)
        .exclude(status=VatPeriod.Status.OPEN)
        .filter(Q(year__gt=period.year) | Q(year=period.year, quarter__gt=period.quarter))
    )
    if later_final.exists():
        raise PostingError("A later quarter is already final; reopen that one first.")
    if period.bank_matches.exists():  # type: ignore[attr-defined]
        raise PostingError("A bank payment is linked to this return; remove that link first.")
    with transaction.atomic():
        if period.settlement_entry is not None:
            reverse_entry(
                period.settlement_entry, description=f"VAT return {period} reopened", user=user
            )
        period.status = VatPeriod.Status.OPEN
        period.settlement_entry = None
        period.payable = None
        period.figures = {}
        period.finalised_at = None
        period.finalised_by = None
        period.save()
        audit.record("vat.reopen", obj=period, summary=f"Reopened VAT return {period}")
    return period


def mark_filed(period: VatPeriod, reference: str = "", user: User | None = None) -> VatPeriod:
    """Record that the finalised return was submitted to the Belastingdienst.

    Args:
        period: A locked quarter.
        reference: Optional reference from the submission receipt.
        user: Who filed it.

    Returns:
        The filed quarter.

    Raises:
        PostingError: If the quarter isn't finalised.
    """
    if period.status != VatPeriod.Status.LOCKED:
        raise PostingError("Finalise the return before marking it filed.")
    period.status = VatPeriod.Status.FILED
    period.filed_at = timezone.now()
    period.filed_by = user
    period.filing_reference = reference[:60]
    period.save(update_fields=["status", "filed_at", "filed_by", "filing_reference"])
    audit.record("vat.filed", obj=period, summary=f"Marked VAT return {period} as filed")
    return period


# --- VAT unity (btw-eenheid) -------------------------------------------------


def unity_of(company: Company) -> VatUnity | None:
    """The VAT unity a company belongs to, if any.

    Args:
        company: The company.

    Returns:
        The unity, or None.
    """
    link = getattr(company, "vat_unity_link", None)
    return link.unity if link is not None else None


def unity_companies(unity: VatUnity) -> list[Company]:
    """Member companies of a unity, representative first.

    Args:
        unity: The unity.

    Returns:
        The companies.
    """
    members = [m.company for m in unity.members.select_related("company")]
    return sorted(members, key=lambda c: (c.pk != unity.representative_id, c.name))


@dataclass
class UnityReturn:
    """The combined return of a VAT unity for one quarter.

    Attributes:
        unity: The unity.
        year: Calendar year.
        quarter: 1 to 4.
        members: ``(company, quarter, return)`` per member, representative first.
        combined: The combined return, rounded once on the totals.
    """

    unity: VatUnity
    year: int
    quarter: int
    members: list[tuple[Company, VatPeriod, VatReturn]]
    combined: VatReturn

    @property
    def periods(self) -> list[VatPeriod]:
        """The members' quarters."""
        return [p for _, p, _ in self.members]

    @property
    def is_open(self) -> bool:
        """True if any member quarter is still open."""
        return any(p.is_open for p in self.periods)

    @property
    def status_label(self) -> str:
        """Open, Finalised or Filed (the least advanced member decides)."""
        statuses = {p.status for p in self.periods}
        for status in (VatPeriod.Status.OPEN, VatPeriod.Status.LOCKED, VatPeriod.Status.FILED):
            if status in statuses:
                return VatPeriod.Status(status).label
        return VatPeriod.Status.OPEN.label

    def column(self, box: str) -> list[ReturnRow | None]:
        """The rows of one box for every member, in member order.

        Args:
            box: Box number.

        Returns:
            One row (or None) per member.
        """
        return [next((r for r in ret.rows if r.box == box), None) for _, _, ret in self.members]


def unity_return(unity: VatUnity, year: int, quarter: int) -> UnityReturn:
    """Add up the members' returns of a VAT unity for one quarter.

    Args:
        unity: The unity.
        year: Calendar year.
        quarter: 1 to 4.

    Returns:
        The combined return with each member's figures.
    """
    day = dt.date(year, 3 * quarter - 2, 1)
    members = []
    turnover: dict[str, Decimal] = {}
    vat: dict[str, Decimal] = {}
    input_vat = ZERO
    late: list[JournalEntry] = []
    late_vat = ZERO
    for company in unity_companies(unity):
        period = period_for(company, day)
        t, v, i = box_totals(period)
        ret = build_form(t, v, i)
        ret.late_entries, ret.late_vat = _late(period)
        members.append((company, period, ret))
        for k, a in t.items():
            turnover[k] = turnover.get(k, ZERO) + a
        for k, a in v.items():
            vat[k] = vat.get(k, ZERO) + a
        input_vat += i
        late += ret.late_entries
        late_vat += ret.late_vat
    combined = build_form(turnover, vat, input_vat)
    combined.late_entries, combined.late_vat = late, late_vat
    return UnityReturn(unity, year, quarter, members, combined)


def finalise_unity(
    unity: VatUnity, year: int, quarter: int, user: User | None = None
) -> UnityReturn:
    """Finalise every member's quarter of a VAT unity together.

    Each member settles its own VAT in cents; the representative also books
    the rounding of the combined return, so the representative's settlement
    account plus the members' add up to the amount on the combined form.

    Args:
        unity: The unity.
        year: Calendar year.
        quarter: 1 to 4.
        user: Who finalises.

    Returns:
        The finalised combined return.

    Raises:
        PostingError: If any member quarter can't be finalised.
    """
    with transaction.atomic():
        ur = unity_return(unity, year, quarter)
        for _, period, _ in ur.members:
            check_can_finalise(VatPeriod.objects.select_for_update().get(pk=period.pk))
        rounding = ur.combined.payable - ur.combined.form_payable
        for company, period, ret in ur.members:
            settle = ret.payable
            if company.pk == unity.representative_id:
                settle -= rounding
            _finalise(period, ret, settle, user)
        audit.record(
            "vat.finalise_unity",
            obj=unity,
            summary=f"Finalised combined VAT return Q{quarter} {year} of {unity}",
        )
    return unity_return(unity, year, quarter)


def mark_unity_filed(
    unity: VatUnity, year: int, quarter: int, reference: str = "", user: User | None = None
) -> None:
    """Mark every member's finalised quarter of a unity as filed.

    Args:
        unity: The unity.
        year: Calendar year.
        quarter: 1 to 4.
        reference: Optional submission reference.
        user: Who filed it.
    """
    with transaction.atomic():
        for _, period, _ in unity_return(unity, year, quarter).members:
            if period.status == VatPeriod.Status.LOCKED:
                mark_filed(period, reference, user)
