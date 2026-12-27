"""Post bills and expenses to the ledger."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

from ledgerax.books.chart import system_account
from ledgerax.books.models import JournalEntry, LedgerAccount
from ledgerax.books.posting import Line, PostingError, post_entry, reverse_entry
from ledgerax.books.tax import apply_tax_rate, line_rate, refresh_rates
from ledgerax.books.vat import rule
from ledgerax.core import audit
from ledgerax.core.money import ZERO, money, vat_in_gross
from ledgerax.purchases.models import Bill, BillLine, Expense
from ledgerax.tenancy.models import Company
from ledgerax.vatschemes.status import can_deduct_vat

if TYPE_CHECKING:
    from ledgerax.users.models import User


def recalculate(bill: Bill) -> Bill:
    """Refresh a bill's totals from its lines and save them.

    Reverse-charged VAT is not paid to the supplier, so it is left out of
    the bill's VAT total and amount to pay. Draft lines first pick up any
    change to their tax rate's percentage.

    Args:
        bill: The bill.

    Returns:
        The same bill, updated.
    """
    if bill.is_draft:
        refresh_rates(bill.lines.select_related("tax_rate", "bill"))
    lines = list(bill.lines.all())
    bill.subtotal = sum((ln.net_amount for ln in lines), ZERO)
    bill.vat_total = sum(
        (ln.vat_amount for ln in lines if not rule(ln.vat_code).reverse_charge), ZERO
    )
    bill.total = bill.subtotal + bill.vat_total
    bill.save(update_fields=["subtotal", "vat_total", "total"])
    return bill


def _vat_lines(
    company: Company, code: str, vat: Decimal, text: str, *, cost: LedgerAccount | None = None
) -> list[Line]:
    """Ledger lines for the VAT on one purchase line.

    Normal purchases: debit input VAT. Reverse charge: debit input VAT and
    credit VAT payable (reverse charge) with the same amount, so the net
    effect is zero but both show on the VAT return.

    A company that can't deduct VAT (small business scheme, no VAT rights)
    passes the cost account: the VAT is then part of the cost, and
    reverse-charged VAT is still owed.

    Args:
        company: The company.
        code: Purchase VAT code.
        vat: VAT amount.
        text: Line description.
        cost: Account that bears VAT that can't be deducted; None when it can.

    Returns:
        Zero, one or two lines.
    """
    if not vat:
        return []
    if cost is not None:
        lines = [Line(cost, debit=vat, description=f"{text} (not deductible)"[:200])]
    else:
        lines = [
            Line(system_account(company, "vat_input"), debit=vat, vat_code=code, description=text)
        ]
    if rule(code).reverse_charge:
        lines.append(
            Line(
                system_account(company, "vat_reverse"),
                credit=vat,
                vat_code=code,
                description=text,
            )
        )
    return lines


def approve_bill(bill: Bill, user: User | None = None) -> Bill:
    """Post a draft bill: costs and input VAT against accounts payable.

    Args:
        bill: The draft bill.
        user: Who approves it.

    Returns:
        The open bill.

    Raises:
        PostingError: If it isn't a draft or has no lines.
    """
    if not bill.is_draft:
        raise PostingError(f"Bill {bill} is already approved.")
    with transaction.atomic():
        recalculate(bill)
        lines: list[BillLine] = list(bill.lines.select_related("expense_account"))
        if not lines:
            raise PostingError("Add at least one line before approving.")
        company = bill.company
        deductible = can_deduct_vat(company, bill.bill_date)
        postings: list[Line] = []
        for ln in lines:
            postings.append(
                Line(
                    ln.expense_account,
                    debit=ln.net_amount,
                    vat_code=ln.vat_code,
                    description=ln.description,
                )
            )
            postings += _vat_lines(
                company,
                ln.vat_code,
                ln.vat_amount,
                f"VAT {ln.description}"[:200],
                cost=None if deductible else ln.expense_account,
            )
        postings.append(
            Line(
                system_account(company, "payables"),
                credit=bill.total,
                contact=bill.contact,
                description=bill.contact.name,
            )
        )
        entry = post_entry(
            company,
            bill.bill_date,
            f"Bill {bill.supplier_reference} {bill.contact.name}",
            postings,
            source=JournalEntry.Source.BILL,
            reference=bill.supplier_reference,
            user=user,
        )
        if bill.due_date is None:
            bill.due_date = bill.contact.due_date_for(bill.bill_date)
        bill.journal_entry = entry
        bill.vat_period = entry.vat_period
        bill.status = Bill.Status.OPEN
        bill.save()
        audit.record("approve", obj=bill, summary=f"Approved bill {bill}")
    return bill


def pay_bill(bill: Bill, date: dt.date, user: User | None = None) -> Bill:
    """Book the payment of an open bill from the bank.

    Args:
        bill: An open bill.
        date: Payment date.
        user: Who records it.

    Returns:
        The paid bill.

    Raises:
        PostingError: If the bill isn't open.
    """
    if bill.status != Bill.Status.OPEN:
        raise PostingError(f"Bill {bill} is not open.")
    company = bill.company
    with transaction.atomic():
        entry = post_entry(
            company,
            date,
            f"Payment bill {bill.supplier_reference} {bill.contact.name}",
            [
                Line(system_account(company, "payables"), debit=bill.total, contact=bill.contact),
                Line(system_account(company, "bank"), credit=bill.total),
            ],
            source=JournalEntry.Source.PAYMENT,
            reference=bill.supplier_reference,
            user=user,
        )
        bill.payment_entry = entry
        bill.paid_on = date
        bill.status = Bill.Status.PAID
        bill.save(update_fields=["payment_entry", "paid_on", "status"])
    return bill


_PAID_FROM_ACCOUNT = {
    Expense.PaidFrom.BANK: "bank",
    Expense.PaidFrom.CASH: "cash",
    Expense.PaidFrom.PRIVATE: "dga_current",
}


def _paid_from_key(company: Company, paid_from: str) -> str:
    """The system account that an expense is paid from.

    A cost paid privately is owed to the director in a BV (current account
    1700), but is a private deposit (0720) in a sole proprietorship or
    partnership: the owner put private money into the business.

    Args:
        company: The company.
        paid_from: An :class:`~ledgerax.purchases.models.Expense.PaidFrom` value.

    Returns:
        The account's system key.
    """
    from ledgerax.books.year_end import is_owner_business

    if paid_from == Expense.PaidFrom.PRIVATE and is_owner_business(company):
        return "private_deposits"
    return _PAID_FROM_ACCOUNT[paid_from]  # type: ignore[index]


def post_expense(
    expense: Expense, user: User | None = None, *, printed_vat: Decimal | None = None
) -> Expense:
    """Save a new expense and post it: cost and input VAT against how it was paid.

    The VAT is worked out from the gross receipt amount and the VAT code,
    unless the VAT printed on the receipt is given (shops round per item, so
    it can be a cent off).

    Args:
        expense: An unsaved (or saved, unposted) expense.
        user: Who enters it.
        printed_vat: VAT on the receipt, used instead of the calculated VAT.
            Ignored for rates that put no VAT on the receipt.

    Returns:
        The saved, posted expense.

    Raises:
        PostingError: If it was already posted.
    """
    if expense.journal_entry_id:
        raise PostingError("This expense is already posted.")
    company = expense.company
    expense.account_id = company.account_id
    expense.gross_amount = money(expense.gross_amount)
    apply_tax_rate(expense)
    r = rule(expense.vat_code)
    rate = line_rate(expense)
    if r.reverse_charge:
        # Paid in full to a foreign seller: no VAT inside the amount, but VAT
        # is declared and deducted on top of it.
        expense.vat_amount = money(expense.gross_amount * rate / 100)
        net = expense.gross_amount
    else:
        expense.vat_amount = (
            vat_in_gross(expense.gross_amount, rate)
            if printed_vat is None or not rate
            else money(printed_vat)
        )
        net = expense.gross_amount - expense.vat_amount
    with transaction.atomic():
        expense.save()
        text = f"{expense.merchant}: {expense.description}"[:200]
        postings = [
            Line(expense.expense_account, debit=net, vat_code=expense.vat_code, description=text)
        ]
        postings += _vat_lines(
            company,
            expense.vat_code,
            expense.vat_amount,
            f"VAT {text}"[:200],
            cost=None if can_deduct_vat(company, expense.date) else expense.expense_account,
        )
        postings.append(
            Line(
                system_account(company, _paid_from_key(company, expense.paid_from)),
                credit=expense.gross_amount,
                description=text,
            )
        )
        entry = post_entry(
            company,
            expense.date,
            f"Expense {text}",
            postings,
            source=JournalEntry.Source.EXPENSE,
            reference=f"EXP-{expense.pk}",
            user=user,
        )
        expense.journal_entry = entry
        expense.vat_period = entry.vat_period
        expense.save(update_fields=["journal_entry", "vat_period", "vat_amount", "gross_amount"])
    return expense


def void_expense(expense: Expense, user: User | None = None) -> Expense:
    """Cancel an expense by reversing its posting. The record stays, marked void.

    Args:
        expense: A posted expense.
        user: Who voids it.

    Returns:
        The voided expense.

    Raises:
        PostingError: If it isn't posted or was voided already.
    """
    if expense.journal_entry is None or expense.is_void:
        raise PostingError("Only posted expenses that are not void can be voided.")
    if expense.bank_matches.exists():  # type: ignore[attr-defined]
        raise PostingError("This expense is linked to a bank line. Remove that link first.")
    with transaction.atomic():
        expense.reversal_entry = reverse_entry(expense.journal_entry, user=user)
        expense.save(update_fields=["reversal_entry"])
        audit.record("void", obj=expense, summary=f"Voided expense {expense}")
    return expense


def payables_summary(company: Company) -> dict[str, Decimal]:
    """Open and overdue amounts owed to suppliers.

    Args:
        company: The company.

    Returns:
        ``{"open": ..., "overdue": ...}``.
    """
    today = dt.date.today()
    total = ZERO
    overdue = ZERO
    for bill in Bill.objects.filter(company=company, status=Bill.Status.OPEN).only(
        "total", "due_date", "status"
    ):
        total += bill.total
        if bill.due_date and bill.due_date < today:
            overdue += bill.total
    return {"open": total, "overdue": overdue}
