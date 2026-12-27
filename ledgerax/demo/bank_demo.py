"""Demo bank statements and VAT returns.

For every demo company with books this finalises the VAT quarters that have
ended, writes a CAMT.053 bank statement covering the customer receipts,
supplier payments, expenses paid from the bank, bank charges and the VAT
payment, and imports it through the real import code, together with the
statement of a savings account. It then runs auto-match once, like a user
would, and uploads a second, newer MT940 file without matching it, so the
screens show matched lines, a finished and an open transfer to savings,
suggestions to confirm and lines nothing fits. The files carry balances that
agree with the books once every line is matched.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from ledgerax.bank.csv_import import ParsedLine
from ledgerax.bank.models import BankAccount, BankRule, BankTransaction
from ledgerax.bank.sample_formats import camt053, mt940
from ledgerax.bank.services import auto_match, default_bank_account, import_statement
from ledgerax.books.models import LedgerAccount, VatPeriod
from ledgerax.books.posting import PostingError
from ledgerax.books.reports import balance_of
from ledgerax.books.vat_return import finalise_period, finalise_unity, unity_of
from ledgerax.core.money import ZERO
from ledgerax.demo.factories import fake
from ledgerax.purchases.models import Bill, Expense
from ledgerax.sales.models import Invoice
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

D = Decimal


def finalise_ended_quarters(company: Company, owner: User, today: dt.date) -> int:
    """Finalise, in order, every quarter of a company that ended before today.

    Companies in a VAT unity are finalised through the unity.

    Args:
        company: A demo company.
        owner: Who finalises.
        today: Reference date.

    Returns:
        The number of quarters finalised.
    """
    done = 0
    unity = unity_of(company)
    for period in VatPeriod.objects.filter(company=company, status=VatPeriod.Status.OPEN).order_by(
        "year", "quarter"
    ):
        if period.end >= today:
            continue
        try:
            if unity is not None:
                finalise_unity(unity, period.year, period.quarter, owner)
            else:
                finalise_period(period, owner)
        except PostingError:
            continue
        done += 1
    return done


def _statement(company: Company, today: dt.date) -> list[ParsedLine]:
    """Make up the bank lines a real statement would show for the demo books.

    Args:
        company: A demo company with books.
        today: Reference date; nothing is dated after it.

    Returns:
        Statement lines, oldest first.
    """
    lines: list[ParsedLine] = []
    for inv in Invoice.objects.filter(
        company=company, status=Invoice.Status.OPEN, kind=Invoice.Kind.INVOICE
    ).select_related("contact"):
        paid_on = inv.issue_date + dt.timedelta(days=fake.random_int(7, 40))
        if paid_on >= today - dt.timedelta(days=5):
            continue
        # Most customers quote the invoice number; some only show their name.
        text = f"Factuur {inv.number}" if fake.random_int(0, 3) else "Betaling openstaande post"
        lines.append(
            ParsedLine(
                paid_on,
                inv.total,
                inv.contact.name,
                f"NL{fake.numerify('##')}RABO0{fake.numerify('#########')}",
                text,
            )
        )
    for bill in Bill.objects.filter(company=company, status=Bill.Status.OPEN).select_related(
        "contact"
    ):
        paid_on = bill.bill_date + dt.timedelta(days=12)
        if paid_on >= today - dt.timedelta(days=18):
            continue
        lines.append(
            ParsedLine(paid_on, -bill.total, bill.contact.name, "", bill.supplier_reference)
        )
    for exp in Expense.objects.filter(
        company=company,
        paid_from=Expense.PaidFrom.BANK,
        reversal_entry__isnull=True,
        date__lte=today,
    ):
        lines.append(ParsedLine(exp.date, -exp.gross_amount, exp.merchant, "", "Betaalautomaat"))
    for period in VatPeriod.objects.filter(company=company).exclude(status=VatPeriod.Status.OPEN):
        pay_on = period.due_date - dt.timedelta(days=3)
        if period.payable and pay_on < today:
            lines.append(
                ParsedLine(
                    pay_on,
                    -period.payable,
                    "Belastingdienst",
                    "NL86INGB0002445588",
                    f"Omzetbelasting {period}",
                )
            )
    month = dt.date(today.year, today.month, 1)
    for _ in range(4):
        month = (month - dt.timedelta(days=1)).replace(day=1)
        lines.append(
            ParsedLine(month, D("-12.95"), "ING Bank", "", "Kosten zakelijk betalingsverkeer")
        )
    # Left for the user: a part payment without a reference.
    lines.append(
        ParsedLine(today - dt.timedelta(days=2), D("500.00"), "Onbekend B.V.", "", "Termijn 1")
    )
    return sorted(lines, key=lambda ln: ln.date)


def _new_lines(company: Company, today: dt.date) -> list[ParsedLine]:
    """Bank lines of a newer statement that the user still has to confirm.

    Args:
        company: A demo company whose older bank lines are already matched.
        today: Reference date.

    Returns:
        Payments of the newest open invoice and bill, and this month's bank charges.
    """
    day = today - dt.timedelta(days=1)
    lines = [ParsedLine(day, D("-12.95"), "ING Bank", "", "Kosten zakelijk betalingsverkeer")]
    invoice = (
        Invoice.objects.filter(
            company=company,
            status=Invoice.Status.OPEN,
            kind=Invoice.Kind.INVOICE,
            bank_matches__isnull=True,
        )
        .order_by("-issue_date", "-id")
        .first()
    )
    if invoice is not None:
        lines.append(
            ParsedLine(day, invoice.total, invoice.contact.name, "", f"Factuur {invoice.number}")
        )
    bill = (
        Bill.objects.filter(company=company, status=Bill.Status.OPEN, bank_matches__isnull=True)
        .order_by("-bill_date", "-id")
        .first()
    )
    if bill is not None:
        lines.append(ParsedLine(day, -bill.total, bill.contact.name, "", "Betaling factuur"))
    return lines


def _ing_iban() -> str:
    """Make up an ING account number with valid check digits.

    Returns:
        The IBAN, without spaces.
    """
    number = f"INGB000{fake.numerify('#######')}"
    digits = int("".join(str(int(char, 36)) for char in f"{number}NL00"))
    return f"NL{98 - digits % 97:02d}{number}"


def _savings_account(company: Company) -> BankAccount:
    """Add a savings account with its own ledger account.

    Args:
        company: A demo company.

    Returns:
        The bank account.
    """
    ledger = LedgerAccount.objects.create(
        account_id=company.account_id,
        company=company,
        code="1110",
        name="Savings account",
        type=LedgerAccount.Type.ASSET,
    )
    return BankAccount.objects.create(
        account_id=company.account_id,
        company=company,
        name="ING savings account",
        iban=_ing_iban(),
        ledger_account=ledger,
    )


def seed_company_bank(company: Company, owner: User, today: dt.date | None = None) -> int:
    """Finalise ended VAT quarters, import a statement, auto-match it, and upload a newer one.

    Args:
        company: A demo company with books.
        owner: The demo user doing it.
        today: Reference date (defaults to today).

    Returns:
        The number of bank lines imported.
    """
    today = today or dt.date.today()
    finalise_ended_quarters(company, owner, today)
    account = default_bank_account(company)
    account.name = "ING business account"
    account.iban = _ing_iban()
    account.save(update_fields=["name", "iban"])
    BankRule.objects.create(
        account_id=company.account_id,
        company=company,
        name="ING charges",
        match_text="Kosten zakelijk betalingsverkeer",
        direction=BankRule.Direction.OUT,
        ledger_account=LedgerAccount.objects.get(company=company, code="4900"),
    )
    savings = _savings_account(company)
    earlier, yesterday = today - dt.timedelta(days=45), today - dt.timedelta(days=1)

    def transfer(day: dt.date, amount: Decimal, other: BankAccount) -> ParsedLine:
        """One side of a transfer between the two accounts."""
        text = "Naar spaarrekening" if other == savings else "Van zakelijke rekening"
        return ParsedLine(day, amount, company.name, other.iban, text)

    everything = [*_statement(company, today), transfer(earlier, D("-1500.00"), savings)]
    closed = today - dt.timedelta(days=2)  # the first statement ends here, the newer one follows
    lines = [ln for ln in everything if ln.date <= closed]
    # Expenses are in the books from the day they are entered; the other lines
    # only once they are matched. This opening balance makes both ends meet.
    booked = sum(
        Expense.objects.filter(
            company=company,
            paid_from=Expense.PaidFrom.BANK,
            reversal_entry__isnull=True,
            date__lte=today,
        ).values_list("gross_amount", flat=True),
        ZERO,
    )
    opening = balance_of(account.ledger_account, today) + booked
    import_statement(
        account, camt053(lines, account.iban, opening, closed), f"ING_{today:%Y%m%d}.xml", owner
    )
    saved = [transfer(earlier, D("1500.00"), account), transfer(yesterday, D("2500.00"), account)]
    import_statement(
        savings, camt053(saved, savings.iban, ZERO, today), f"ING_savings_{today:%Y%m%d}.xml", owner
    )
    auto_match(company, owner)
    newer = [
        *(ln for ln in everything if ln.date > closed),
        *_new_lines(company, today),
        transfer(yesterday, D("-2500.00"), savings),
    ]
    opening += sum((ln.amount for ln in lines), ZERO)
    import_statement(
        account, mt940(newer, account.iban, opening, today), f"ING_{today:%Y%m%d}.940", owner
    )
    return BankTransaction.objects.filter(company=company).count()
