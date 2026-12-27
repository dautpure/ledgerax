"""Corrections of filed VAT returns: next return or a separate suppletie.

A posting with VAT dated in a final quarter lands in the next open return
(:func:`ledgerax.books.posting.next_open_period`). The Belastingdienst allows
that for corrections of up to EUR 1,000 VAT. Above it a supplementary return
(suppletie) for the old quarter is required, within 8 weeks of finding the
error. This module groups such postings per old quarter, says which route
applies, compares the boxes as declared with the boxes as corrected, and
records what the user decided and filed. Ledgerax never files anything.

The Belastingdienst does not say whether the limit is tested per quarter or
on all corrections together, so both are tested and the stricter one wins.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import F, QuerySet
from django.utils import timezone

from ledgerax.books.models import (
    JournalEntry,
    JournalLine,
    VatCorrection,
    VatCorrectionEntry,
    VatPeriod,
)
from ledgerax.books.posting import PostingError, reverse_entry
from ledgerax.books.reports import vat_totals
from ledgerax.books.vat_return import (
    SUPPLETIE_THRESHOLD,
    VatReturn,
    box_totals,
    build_form,
    form_figures,
    settle_vat,
    unity_of,
    vat_balances,
)
from ledgerax.core import audit
from ledgerax.core.money import ZERO
from ledgerax.tenancy.models import Company

if TYPE_CHECKING:
    from ledgerax.users.models import User

#: Time to file a suppletie after finding the error.
FILING_TERM = dt.timedelta(weeks=8)
#: Years after the corrected year in which a correction can still be filed.
CORRECTION_YEARS = 5

Route = VatCorrection.Route
Status = VatCorrection.Status


def needs_suppletie(net_per_quarter: Iterable[Decimal]) -> bool:
    """Tell whether corrections must go into a suppletie.

    Args:
        net_per_quarter: Net VAT of the corrections, one amount per corrected
            quarter (negative = you declared too much).

    Returns:
        True when one quarter, or all of them together, is more than
        EUR 1,000 either way. Exactly EUR 1,000 may go in the next return.
    """
    amounts = list(net_per_quarter)
    return any(abs(a) > SUPPLETIE_THRESHOLD for a in [*amounts, sum(amounts, ZERO)])


@dataclass(frozen=True)
class DiffRow:
    """One box of the return form: as declared, as corrected, and the difference.

    Attributes:
        box: Box number, e.g. ``1a``.
        label: What the box holds.
        turnover_before: Turnover declared before (``None``: box has none).
        turnover_after: Corrected turnover.
        vat_before: VAT declared before (``None``: box has none).
        vat_after: Corrected VAT.
        is_total: True for 5a, 5c and 5g.
    """

    box: str
    label: str
    turnover_before: Decimal | None
    turnover_after: Decimal | None
    vat_before: Decimal | None
    vat_after: Decimal | None
    is_total: bool = False

    @property
    def turnover_diff(self) -> Decimal | None:
        """Corrected minus declared turnover."""
        if self.turnover_after is None:
            return None
        return self.turnover_after - (self.turnover_before or ZERO)

    @property
    def vat_diff(self) -> Decimal | None:
        """Corrected minus declared VAT."""
        if self.vat_after is None:
            return None
        return self.vat_after - (self.vat_before or ZERO)

    @property
    def changed(self) -> bool:
        """True if either figure differs."""
        return bool(self.turnover_diff or self.vat_diff)


def _amount(value: object) -> Decimal | None:
    """Read a stored figure.

    Args:
        value: A string or None.

    Returns:
        The amount, or None.
    """
    return None if value is None else Decimal(str(value))


def diff_rows(before: list[dict], after: list[dict]) -> list[DiffRow]:
    """Compare two sets of form figures box by box.

    Args:
        before: Figures as declared (:func:`~ledgerax.books.vat_return.form_figures`).
        after: Figures as corrected.

    Returns:
        One row per box, in form order.
    """
    labels = {r.box: r for r in build_form({}, {}, ZERO).rows}
    old = {b["box"]: b for b in before}
    return [
        DiffRow(
            b["box"],
            labels[b["box"]].label,
            _amount(old.get(b["box"], {}).get("turnover")),
            _amount(b["turnover"]),
            _amount(old.get(b["box"], {}).get("vat")),
            _amount(b["vat"]),
            labels[b["box"]].is_total,
        )
        for b in after
    ]


@dataclass
class Case:
    """The corrections of one old quarter, with what was decided about them.

    Attributes:
        period: The final quarter that is corrected.
        entries: The postings.
        net: Their net VAT in cents (positive = more to pay).
        row: The recorded decision, if any.
        unlinked: Postings not covered by ``row`` yet.
        required: A suppletie is required (see :func:`needs_suppletie`).
    """

    period: VatPeriod
    entries: list[JournalEntry]
    net: Decimal
    row: VatCorrection | None = None
    unlinked: list[JournalEntry] = field(default_factory=list)
    required: bool = False

    @property
    def route(self) -> str:
        """The recorded route; undecided while postings are not covered by it."""
        if self.row is None or (self.unlinked and not self.is_filed):
            return Route.UNDECIDED
        return self.row.route

    @property
    def is_filed(self) -> bool:
        """True once the suppletie was marked filed."""
        return self.row is not None and self.row.is_filed

    @property
    def needs_action(self) -> bool:
        """True while a suppletie must still be chosen or filed."""
        if self.is_filed:
            return False
        return self.route == Route.SUPPLETIE or (self.required and self.route == Route.UNDECIDED)

    @property
    def found_on(self) -> dt.date:
        """When the error was found: as recorded, else when the first posting was made."""
        if self.row is not None:
            return self.row.found_on
        return min(timezone.localdate(e.created_at) for e in self.entries)

    @property
    def deadline(self) -> dt.date:
        """Last day to file the suppletie: 8 weeks after the error was found."""
        return self.found_on + FILING_TERM

    @property
    def interest_free_until(self) -> dt.date:
        """Last day to file without tax interest: 3 months after the corrected year."""
        return dt.date(self.period.year + 1, 3, 31)

    @property
    def last_year(self) -> dt.date:
        """Last day on which this quarter can still be corrected."""
        return dt.date(self.period.year + CORRECTION_YEARS, 12, 31)

    @property
    def rows(self) -> list[DiffRow]:
        """The boxes as declared, as corrected and the difference."""
        if self.is_filed and self.row is not None:
            return diff_rows(self.row.figures_before["boxes"], self.row.figures_after["boxes"])
        return diff_rows(declared(self.period), form_figures(corrected(self.period, self.entries)))

    @property
    def changed_boxes(self) -> list[DiffRow]:
        """The boxes to adjust, without the totals that follow from them."""
        return [r for r in self.rows if r.changed and not r.is_total]

    @property
    def reported_in(self) -> list[VatPeriod]:
        """The regular returns the postings are in now, oldest first."""
        found = {e.vat_period.pk: e.vat_period for e in self.entries if e.vat_period}
        return sorted(found.values(), key=lambda p: (p.year, p.quarter))

    @property
    def declared_before(self) -> Decimal:
        """VAT declared for the quarter before (box 5g), in whole euros."""
        return next(r.vat_before for r in self.rows if r.box == "5g") or ZERO

    @property
    def to_pay(self) -> Decimal:
        """Extra VAT to pay in whole euros (negative = refund)."""
        return next(r.vat_diff for r in self.rows if r.box == "5g") or ZERO


def _coded(entries: Iterable[JournalEntry]) -> QuerySet[JournalLine]:
    """The VAT-coded lines of some postings.

    Args:
        entries: The postings.

    Returns:
        A queryset of lines.
    """
    return JournalLine.objects.filter(entry__in=[e.pk for e in entries]).exclude(vat_code="")


def net_vat(entries: Iterable[JournalEntry]) -> Decimal:
    """Net VAT of postings: VAT due less input VAT.

    Args:
        entries: The postings.

    Returns:
        The amount in cents; positive means more to pay.
    """
    _, vat, input_vat = vat_totals(_coded(entries))
    return sum(vat.values(), ZERO) - input_vat


def _filed_rows(period: VatPeriod) -> QuerySet[VatCorrection]:
    """Suppleties filed for a quarter, latest first.

    Args:
        period: The corrected quarter.

    Returns:
        A queryset.
    """
    return VatCorrection.objects.filter(period=period, status=Status.FILED).order_by("-id")


def declared(period: VatPeriod) -> list[dict]:
    """The figures declared for a quarter so far.

    Args:
        period: A final quarter.

    Returns:
        The boxes of its last filed suppletie, else of its return.
    """
    last = _filed_rows(period).first()
    if last is not None:
        return last.figures_after["boxes"]
    stored = (period.figures or {}).get("boxes")
    return stored or form_figures(build_form(*box_totals(period)))


def corrected(period: VatPeriod, entries: Iterable[JournalEntry]) -> VatReturn:
    """The return a quarter should have had.

    Args:
        period: The corrected quarter.
        entries: Postings to add to what was declared.

    Returns:
        The quarter's return with earlier suppleties and these postings in it.
    """
    turnover, vat, input_vat = box_totals(period)
    earlier = JournalEntry.objects.filter(
        vat_correction_link__correction__in=_filed_rows(period).values("pk")
    )
    t, v, i = vat_totals(_coded([*earlier, *entries]))
    for box, amount in t.items():
        turnover[box] = turnover.get(box, ZERO) + amount
    for box, amount in v.items():
        vat[box] = vat.get(box, ZERO) + amount
    return build_form(turnover, vat, input_vat + i)


def open_cases(company: Company) -> list[Case]:
    """Corrections that are not declared yet, oldest quarter first.

    A company in a VAT unity has none here: the unity files one combined
    return, and its page warns about large late postings.

    Args:
        company: The company.

    Returns:
        One case per corrected quarter.
    """
    if unity_of(company) is not None:
        return []
    periods = {(p.year, p.quarter): p for p in VatPeriod.objects.filter(company=company)}
    found: dict[int, Case] = {}

    def case(period: VatPeriod) -> Case:
        """The case of a quarter, created on first use."""
        return found.setdefault(period.pk, Case(period, [], ZERO))

    rows = VatCorrection.objects.filter(company=company, status=Status.OPEN)
    for row in rows.select_related("period").prefetch_related("links__entry__vat_period"):
        entries = [link.entry for link in row.links.all()]
        # Once the return they went into is final, the correction is declared.
        if row.route != Route.SUPPLETIE:
            entries = [e for e in entries if e.vat_period and e.vat_period.is_open]
        if entries:
            c = case(row.period)
            c.row = row
            c.entries += entries
    loose = (
        JournalEntry.objects.filter(
            company=company,
            vat_period__status=VatPeriod.Status.OPEN,
            vat_correction_link__isnull=True,
            lines__vat_code__gt="",
        )
        .annotate(y=F("vat_period__year"), q=F("vat_period__quarter"))
        .distinct()
        .order_by("date", "id")
    )
    for entry in loose:
        key = (entry.date.year, (entry.date.month - 1) // 3 + 1)
        old = periods.get(key)
        if key < (entry.y, entry.q) and old is not None and old.is_final:
            c = case(old)
            c.entries.append(entry)
            c.unlinked.append(entry)
    out = sorted(found.values(), key=lambda c: (c.period.year, c.period.quarter))
    for c in out:
        c.net = net_vat(c.entries)
    required = needs_suppletie(c.net for c in out)
    for c in out:
        c.required = required
    return out


def open_case(period: VatPeriod) -> Case | None:
    """The undeclared corrections of one quarter.

    Args:
        period: The corrected quarter.

    Returns:
        The case, or None.
    """
    return next((c for c in open_cases(period.company) if c.period.pk == period.pk), None)


def filed_case(row: VatCorrection) -> Case:
    """A filed suppletie as a case, with its figures as they were filed.

    Args:
        row: A filed correction.

    Returns:
        The case.
    """
    entries = [link.entry for link in row.links.select_related("entry")]
    return Case(row.period, entries, row.net_vat or ZERO, row, required=True)


def filed_cases(company: Company) -> list[Case]:
    """Every suppletie marked filed, latest first.

    Args:
        company: The company.

    Returns:
        The cases.
    """
    rows = VatCorrection.objects.filter(company=company, status=Status.FILED)
    return [filed_case(r) for r in rows.select_related("period", "filed_by").order_by("-id")]


def undecided_for(period: VatPeriod) -> list[Case]:
    """Large corrections without a route that would end up in a quarter's return.

    Args:
        period: The open quarter about to be finalised.

    Returns:
        The cases that must be decided first.
    """
    return [
        c
        for c in open_cases(period.company)
        if c.required
        and c.route == Route.UNDECIDED
        and any(e.vat_period_id == period.pk for e in c.entries)
    ]


def _open_row(period: VatPeriod, found_on: dt.date, user: User | None) -> VatCorrection:
    """The undeclared correction row of a quarter, created when missing.

    Args:
        period: The corrected quarter.
        found_on: Used for a new row.
        user: Who acts.

    Returns:
        The row.
    """
    case = open_case(period)
    if case is not None and case.row is not None:
        return case.row
    return VatCorrection.objects.create(
        account_id=period.account_id,
        company=period.company,
        period=period,
        found_on=found_on,
        created_by=user,
    )


def _link(row: VatCorrection, entries: Iterable[JournalEntry]) -> None:
    """Put postings under a correction.

    Args:
        row: The correction.
        entries: Postings that are in no correction yet.
    """
    for entry in entries:
        VatCorrectionEntry.objects.create(account_id=row.account_id, correction=row, entry=entry)


def _lock_periods(company: Company) -> None:
    """Hold the company's VAT quarters, so none is finalised while a route changes.

    Args:
        company: The company.
    """
    list(VatPeriod.objects.select_for_update().filter(company=company).order_by("pk"))


def choose_route(
    period: VatPeriod, route: str, found_on: dt.date | None = None, user: User | None = None
) -> VatCorrection:
    """Decide where a quarter's corrections are declared.

    Args:
        period: The corrected quarter.
        route: In the next return, or a suppletie.
        found_on: When the error was found; keeps the known date when empty.
        user: Who decides.

    Returns:
        The correction, covering every open posting of the quarter.

    Raises:
        PostingError: If there is nothing to correct, the quarter's return
            was not filed yet, a posting is already in a final return, or
            the date is in the future.
    """
    if route not in (Route.NEXT_RETURN, Route.SUPPLETIE):
        raise PostingError("Choose the next return or a suppletie.")
    if found_on and found_on > timezone.localdate():
        raise PostingError("The error can't have been found in the future.")
    with transaction.atomic():
        _lock_periods(period.company)
        period = VatPeriod.objects.get(pk=period.pk)
        case = open_case(period)
        if case is None:
            raise PostingError(f"There are no open corrections for {period}.")
        if route == Route.SUPPLETIE and period.status != VatPeriod.Status.FILED:
            raise PostingError(
                f"{period} is not marked filed. Mark it filed first; a suppletie corrects a "
                "return that was sent."
            )
        if any(e.vat_period is None or e.vat_period.is_final for e in case.entries):
            raise PostingError(
                "The return of the quarter these postings are in is already final. "
                "Reopen that return to choose another route."
            )
        row = _open_row(period, found_on or case.found_on, user)
        _link(row, case.unlinked)
        row.route = route
        row.found_on = found_on or row.found_on
        row.save(update_fields=["route", "found_on"])
        audit.record(
            "vat.correction_route",
            obj=row,
            summary=f"{row}: {row.get_route_display().lower()} ({case.net} VAT)",
            changes={"route": route, "net_vat": str(case.net), "found_on": str(row.found_on)},
        )
    return row


def assign_entry(entry: JournalEntry, period: VatPeriod, user: User | None = None) -> VatCorrection:
    """Say that a posting corrects an older quarter than its date shows.

    Needed when the error is found after the year was closed: the posting
    then has a date in the new year.

    Args:
        entry: A posting with VAT in a quarter that is still open.
        period: The final quarter it belongs to.
        user: Who assigns.

    Returns:
        The quarter's correction, with no route chosen for the new posting yet.

    Raises:
        PostingError: If the posting or the quarter doesn't qualify.
    """
    if entry.company_id != period.company_id:
        raise PostingError("That posting belongs to another company.")
    if unity_of(period.company) is not None:
        raise PostingError("In a VAT unity, corrections are made on the combined return.")
    with transaction.atomic():
        _lock_periods(period.company)
        period = VatPeriod.objects.get(pk=period.pk)
        entry = JournalEntry.objects.select_related("vat_period").get(pk=entry.pk)
        target = entry.vat_period
        if not entry.lines.filter(vat_code__gt="").exists():
            raise PostingError(f"{entry.number} has no VAT, so there is nothing to correct.")
        if target is None or target.is_final:
            raise PostingError(f"The VAT of {entry.number} is already in a final return.")
        if VatCorrectionEntry.objects.filter(entry=entry).exists():
            raise PostingError(f"{entry.number} is already part of a correction.")
        if period.is_open or (period.year, period.quarter) >= (target.year, target.quarter):
            raise PostingError("Choose an earlier quarter whose return is final.")
        row = _open_row(period, timezone.localdate(entry.created_at), user)
        _link(row, [entry])
        if row.route != Route.UNDECIDED:
            row.route = Route.UNDECIDED
            row.save(update_fields=["route"])
        audit.record(
            "vat.correction_assign", obj=row, summary=f"{entry.number} corrects VAT return {period}"
        )
    return row


def clear_route(row: VatCorrection, user: User | None = None) -> None:
    """Undo a choice that was not filed: the postings go back to the next return.

    Args:
        row: An open correction.
        user: Who undoes it.

    Raises:
        PostingError: If it was filed, or the return its postings would go
            back to is final.
    """
    with transaction.atomic():
        _lock_periods(row.company)
        row = VatCorrection.objects.select_for_update().get(pk=row.pk)
        if row.is_filed:
            raise PostingError("This suppletie is marked filed. Undo the filing first.")
        final = row.links.exclude(entry__vat_period__status=VatPeriod.Status.OPEN)
        if final.exists():
            raise PostingError(
                "The next return is already final, so these postings can't go back into it."
            )
        audit.record("vat.correction_undo", obj=row, summary=f"{row}: choice undone")
        row.delete()


def mark_suppletie_filed(
    row: VatCorrection, filed_on: dt.date, reference: str = "", user: User | None = None
) -> VatCorrection:
    """Record that the user filed the suppletie, and book its VAT to the settlement account.

    Args:
        row: An open correction with the suppletie route.
        filed_on: Date it was filed; also the booking date.
        reference: Optional reference from the receipt.
        user: Who filed it.

    Returns:
        The filed correction, with its figures frozen.

    Raises:
        PostingError: If the route is not a suppletie, postings were added
            since, or the date is wrong or in a closed year.
    """
    with transaction.atomic():
        row = VatCorrection.objects.select_for_update().get(pk=row.pk)
        if row.is_filed:
            raise PostingError("This suppletie is already marked filed.")
        case = open_case(row.period)
        if case is None or case.row != row or case.route != Route.SUPPLETIE:
            raise PostingError("Choose the suppletie route for every posting first.")
        if filed_on > timezone.localdate() or filed_on < row.found_on:
            raise PostingError("The filing date must be between the date found and today.")
        before = declared(row.period)
        after = form_figures(corrected(row.period, case.entries))
        row.net_vat, row.payable = case.net, case.to_pay
        row.settlement_entry = settle_vat(
            row.company,
            filed_on,
            vat_balances(_coded(case.entries)),
            case.to_pay,
            label=f"Suppletie {row.period}",
            reference=f"SUPPL {row.period}",
            user=user,
        )
        row.figures_before, row.figures_after = {"boxes": before}, {"boxes": after}
        row.status, row.filed_on, row.filed_by = Status.FILED, filed_on, user
        row.reference = reference[:60]
        row.save()
        audit.record(
            "vat.suppletie_filed",
            obj=row,
            summary=f"Marked suppletie {row.period} as filed: {row.payable} to pay",
            changes={"payable": str(row.payable), "filed_on": str(filed_on)},
        )
    return row


def undo_filed(row: VatCorrection, user: User | None = None) -> VatCorrection:
    """Undo "marked filed": reverse the settlement posting and open the suppletie again.

    Args:
        row: A filed correction.
        user: Who undoes it.

    Returns:
        The open correction.

    Raises:
        PostingError: If it isn't filed, or a later suppletie for the same
            quarter builds on it.
    """
    with transaction.atomic():
        row = VatCorrection.objects.select_for_update().get(pk=row.pk)
        if not row.is_filed:
            raise PostingError("This suppletie is not marked filed.")
        if VatCorrection.objects.filter(period=row.period, pk__gt=row.pk).exists():
            raise PostingError("A later correction of this quarter exists; undo that one first.")
        entry, row.settlement_entry = row.settlement_entry, None
        row.status, row.filed_on, row.filed_by, row.reference = Status.OPEN, None, None, ""
        row.net_vat, row.payable = None, None
        row.figures_before, row.figures_after = {}, {}
        row.save()
        if entry is not None:
            reverse_entry(entry, user=user, description=f"Suppletie {row.period}: filing undone")
        audit.record("vat.suppletie_undo", obj=row, summary=f"Undid filing of {row}")
    return row
