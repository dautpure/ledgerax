"""Invoice workflow: totals, finalising (numbering + posting), payments, credit notes."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from ledgerax.books.chart import revenue_account, system_account
from ledgerax.books.models import JournalEntry
from ledgerax.books.posting import Line, PostingError, next_number, post_entry
from ledgerax.books.tax import line_rate, refresh_rates
from ledgerax.books.vat import rule, vat_account_key
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money, vat_on_net
from ledgerax.sales.lines import SalesLine
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.texts import text
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.checks import check_schemes

if TYPE_CHECKING:
    from ledgerax.users.models import User


@dataclass(frozen=True)
class VatLine:
    """VAT of one code on a document, for the totals block.

    Attributes:
        code: VAT code.
        label: Human label of the code.
        rate: Rate in percent.
        base: Net amount the VAT is charged on.
        vat: VAT amount.
        note: Mandatory invoice text for the code, if any.
    """

    code: str
    label: str
    rate: Decimal
    base: Decimal
    vat: Decimal
    note: str


def vat_breakdown(lines: Sequence[InvoiceLine | SalesLine]) -> list[VatLine]:
    """Group line amounts per VAT code and rate and compute the VAT per group.

    VAT is computed on the total per code, not per line, which is what Dutch
    invoices normally show and avoids rounding differences.

    Args:
        lines: The document lines.

    Returns:
        One row per VAT code and rate used, in code order. The label and
        invoice note come from the company's tax rate.
    """
    bases: dict[tuple[str, Decimal], Decimal] = defaultdict(lambda: ZERO)
    labels: dict[tuple[str, Decimal], tuple[str, str]] = {}
    for line in lines:
        key = (line.vat_code, line_rate(line))
        bases[key] += money(line.quantity * line.unit_price)
        if key not in labels:
            r = rule(line.vat_code)
            tax = line.tax_rate if line.tax_rate_id else None
            labels[key] = (
                tax.name if tax else r.code.label,
                tax.invoice_note if tax else r.invoice_note,
            )
    rows = []
    for key in sorted(bases):
        code, rate = key
        r = rule(code)
        vat = vat_on_net(bases[key], rate) if rate > 0 and not r.reverse_charge else ZERO
        label, note = labels[key]
        rows.append(VatLine(code, label, rate, bases[key], vat, note))
    return rows


def recalculate(invoice: Invoice) -> Invoice:
    """Refresh a draft's subtotal, VAT and total from its lines and save them.

    Draft lines first pick up any change to their tax rate's percentage,
    except on a credit note for an invoice, which keeps the invoice's rates.

    Args:
        invoice: A draft invoice or credit note.

    Returns:
        The same invoice, updated.
    """
    if invoice.is_draft and not invoice.credited_invoice_id:
        refresh_rates(invoice.lines.select_related("tax_rate", "invoice"))
    rows = vat_breakdown(list(invoice.lines.select_related("tax_rate")))
    invoice.subtotal = sum((r.base for r in rows), ZERO)
    invoice.vat_total = sum((r.vat for r in rows), ZERO)
    invoice.total = invoice.subtotal + invoice.vat_total
    invoice.save(update_fields=["subtotal", "vat_total", "total"])
    return invoice


def _check_ready(invoice: Invoice) -> list[InvoiceLine]:
    """Check a draft can be finalised.

    Args:
        invoice: The draft.

    Returns:
        Its lines.

    Raises:
        PostingError: If it isn't a draft, has no lines, or uses reverse
            charge without the customer's VAT number, or its VAT doesn't fit
            the KOR, ICP or OSS rules
            (:func:`~ledgerax.vatschemes.checks.check_schemes`).
    """
    if not invoice.is_draft:
        raise PostingError(f"{invoice} is already final.")
    lines = list(invoice.lines.select_related("revenue_account", "tax_rate"))
    if not lines:
        raise PostingError("Add at least one line before finalising.")
    if any(rule(ln.vat_code).reverse_charge for ln in lines) and not invoice.contact.vat_number:
        raise PostingError(
            f"Reverse-charged VAT needs the customer's VAT number. Add it to {invoice.contact}."
        )
    check_schemes(invoice, lines)
    if invoice.subtotal == ZERO and all(ln.net_amount == ZERO for ln in lines):
        raise PostingError("The invoice total is zero.")
    return lines


def finalise(invoice: Invoice, user: User | None = None) -> Invoice:
    """Number a draft, post it to the ledger and link it to its VAT period.

    Posting for an invoice: debit receivables with the total; credit revenue
    per line and VAT payable per code. A credit note posts the mirror image.

    Args:
        invoice: The draft invoice or credit note.
        user: Who finalises it.

    Returns:
        The finalised invoice.

    Raises:
        PostingError: If it can't be finalised (see :func:`_check_ready`), or
            its VAT period is already filed.
    """
    with transaction.atomic():
        invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
        recalculate(invoice)
        lines = _check_ready(invoice)
        company = invoice.company
        year = invoice.issue_date.year
        if invoice.is_credit_note:
            invoice.number = f"CN{year}-{next_number(company, f'credit-note-{year}'):04d}"
        else:
            invoice.number = f"{year}-{next_number(company, f'invoice-{year}'):04d}"
        if invoice.due_date is None:
            invoice.due_date = invoice.contact.due_date_for(invoice.issue_date)
        flip = invoice.is_credit_note
        postings: list[Line] = []

        def add(account: object, amount: Decimal, *, debit: bool, **extra: object) -> None:
            """Append a line, swapping sides for credit notes."""
            side = debit != flip
            postings.append(
                Line(
                    account=account,  # type: ignore[arg-type]
                    debit=amount if side else ZERO,
                    credit=ZERO if side else amount,
                    **extra,  # type: ignore[arg-type]
                )
            )

        add(
            system_account(company, "receivables"),
            invoice.total,
            debit=True,
            description=invoice.contact.name,
            contact=invoice.contact,
        )
        for ln in lines:
            account = ln.revenue_account or revenue_account(company, ln.vat_code)
            add(
                account,
                ln.net_amount,
                debit=False,
                description=ln.description,
                vat_code=ln.vat_code,
            )
        for row in vat_breakdown(lines):
            if row.vat:
                add(
                    system_account(company, vat_account_key(row.code)),
                    row.vat,
                    debit=False,
                    description=f"VAT {row.rate}%",
                    vat_code=row.code,
                )
        label = "Credit note" if flip else "Invoice"
        entry = post_entry(
            company,
            invoice.issue_date,
            f"{label} {invoice.number} {invoice.contact.name}",
            postings,
            source=JournalEntry.Source.CREDIT_NOTE if flip else JournalEntry.Source.INVOICE,
            reference=invoice.number,
            user=user,
        )
        invoice.journal_entry = entry
        invoice.vat_period = entry.vat_period
        invoice.status = Invoice.Status.OPEN
        invoice.finalised_at = timezone.now()
        invoice.save()
        credited = invoice.credited_invoice
        if flip and credited is not None and credited.status == Invoice.Status.OPEN:
            already = sum(
                (cn.total for cn in credited.credit_notes.exclude(status=Invoice.Status.DRAFT)),
                ZERO,
            )
            if already >= credited.total:
                credited.status = Invoice.Status.CREDITED
                credited.save(update_fields=["status"])
                invoice.status = Invoice.Status.PAID  # settled against the invoice
                invoice.save(update_fields=["status"])
        audit.record("finalise", obj=invoice, summary=f"Finalised {invoice}")
    return invoice


def record_payment(invoice: Invoice, date: dt.date, user: User | None = None) -> Invoice:
    """Book the customer's payment (or the refund of a credit note) through the bank.

    Bank reconciliation in phase 3 will call this when a matching bank line
    is found; until then users record payments by hand.

    Args:
        invoice: An open invoice or credit note.
        date: Payment date.
        user: Who records it.

    Returns:
        The paid invoice.

    Raises:
        PostingError: If the invoice isn't open.
    """
    if invoice.status != Invoice.Status.OPEN:
        raise PostingError(f"{invoice} is not open.")
    company = invoice.company
    bank = system_account(company, "bank")
    receivables = system_account(company, "receivables")
    amount = invoice.total
    debit, credit = (receivables, bank) if invoice.is_credit_note else (bank, receivables)
    with transaction.atomic():
        entry = post_entry(
            company,
            date,
            f"Payment {invoice.number} {invoice.contact.name}",
            [
                Line(debit, debit=amount, contact=invoice.contact),
                Line(credit, credit=amount, contact=invoice.contact),
            ],
            source=JournalEntry.Source.PAYMENT,
            reference=invoice.number,
            user=user,
        )
        invoice.payment_entry = entry
        invoice.paid_on = date
        invoice.status = Invoice.Status.PAID
        invoice.save(update_fields=["payment_entry", "paid_on", "status"])
    return invoice


def create_credit_note(invoice: Invoice) -> Invoice:
    """Start a draft credit note that cancels a finalised invoice in full.

    The user can edit the draft (e.g. credit only one line) before finalising.

    Args:
        invoice: A finalised invoice.

    Returns:
        The new draft credit note.

    Raises:
        PostingError: If the invoice is a draft or a credit note itself.
    """
    if invoice.is_draft or invoice.is_credit_note:
        raise PostingError("Only finalised invoices can be credited.")
    with transaction.atomic():
        note = Invoice.objects.create(
            account_id=invoice.account_id,
            company=invoice.company,
            contact=invoice.contact,
            kind=Invoice.Kind.CREDIT_NOTE,
            issue_date=dt.date.today(),
            reference=invoice.reference,
            language=invoice.language,
            notes=text(invoice.language, "credit_note_for").format(number=invoice.number),
            credited_invoice=invoice,
        )
        for ln in invoice.lines.all():
            copy = InvoiceLine.objects.create(
                invoice=note,
                position=ln.position,
                description=ln.description,
                quantity=ln.quantity,
                unit_price=ln.unit_price,
                vat_code=ln.vat_code,
                tax_rate=ln.tax_rate,
                item=ln.item,
                revenue_account=ln.revenue_account,
            )
            # Credit at the rate the invoice used, even if the rate changed since.
            InvoiceLine.objects.filter(pk=copy.pk).update(
                vat_code=ln.vat_code, vat_rate=line_rate(ln)
            )
        recalculate(note)
    return note


def receivables_summary(company: Company) -> dict[str, Decimal]:
    """Open and overdue amounts owed by customers.

    Args:
        company: The company.

    Returns:
        ``{"open": ..., "overdue": ...}``; credit notes reduce the open amount.
    """
    today = dt.date.today()
    open_docs = Invoice.objects.filter(company=company, status=Invoice.Status.OPEN)
    total = ZERO
    overdue = ZERO
    for inv in open_docs.only("kind", "total", "due_date", "status"):
        total += inv.signed_total
        if not inv.is_credit_note and inv.due_date and inv.due_date < today:
            overdue += inv.total
    return {"open": total, "overdue": overdue}
