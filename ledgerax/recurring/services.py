"""Make the invoices of recurring schedules, and start, pause and stop them."""

from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from ledgerax.books.chart import ensure_chart
from ledgerax.books.posting import PostingError
from ledgerax.compliance.reminders import recipients
from ledgerax.core import audit
from ledgerax.core.rls import bypass_rls, tenant_context
from ledgerax.crm.models import Contact
from ledgerax.modules.rules import modules_for
from ledgerax.recurring.models import (
    PERIOD_MARK,
    RecurringInvoice,
    RecurringLine,
    RecurringRun,
    add_months,
)
from ledgerax.sales.lines import copy_lines
from ledgerax.sales.models import Invoice, InvoiceLine
from ledgerax.sales.services import finalise, recalculate
from ledgerax.tenancy.models import Company
from ledgerax.users.models import User

logger = logging.getLogger(__name__)

#: Most invoices one schedule makes in one go; more means the dates are wrong.
MAX_CATCH_UP = 12


class RecurringError(ValueError):
    """The schedule can't do that; the message is shown to the user."""


def _blocked(recurring: RecurringInvoice) -> str:
    """Why a schedule may not make invoices now.

    Args:
        recurring: The schedule.

    Returns:
        The reason, or an empty string.
    """
    if not recurring.contact.is_active or not recurring.contact.is_customer:
        return f"{recurring.contact} is archived or no longer a customer."
    if not modules_for(recurring.company).has("sales"):
        return "Sales is switched off for this company."
    if not recurring.lines.exists():
        return "There are no lines."
    return ""


def _make_one(recurring: RecurringInvoice, today: dt.date) -> Invoice:
    """Make the invoice for the schedule's next date and move the schedule on.

    The invoice is dated today, also when the job is late: an invoice is
    never back-dated. The period in the text follows the scheduled date.

    Args:
        recurring: A locked, active schedule.
        today: The invoice date.

    Returns:
        The draft invoice.
    """
    scheduled = recurring.next_date
    period = recurring.period_label(scheduled)
    invoice = Invoice.objects.create(
        account_id=recurring.account_id,
        company=recurring.company,
        contact=recurring.contact,
        issue_date=today,
        reference=recurring.reference,
        notes=recurring.notes.replace(PERIOD_MARK, period),
    )
    lines = recurring.lines.select_related("tax_rate", "item", "revenue_account")
    copy_lines(
        lines,
        InvoiceLine,
        {"invoice": invoice},
        describe=lambda text: text.replace(PERIOD_MARK, period),
    )
    recalculate(invoice)
    RecurringRun.objects.create(
        account_id=recurring.account_id,
        recurring=recurring,
        scheduled_for=scheduled,
        invoice=invoice,
    )
    recurring.next_date = recurring.date_after(scheduled)
    if recurring.end_date and recurring.next_date > recurring.end_date:
        recurring.status = RecurringInvoice.Status.ENDED
    return invoice


def run_one(
    recurring: RecurringInvoice, today: dt.date | None = None, user: User | None = None
) -> list[Invoice]:
    """Make every invoice of one schedule that is due.

    A schedule that can't run (customer archived, sales switched off, no
    lines) is paused with the reason. An invoice that can't be finalised
    stays a draft, with the reason on the schedule.

    Args:
        recurring: The schedule.
        today: Reference date (defaults to today).
        user: Who pressed the button; None for the daily job.

    Returns:
        The invoices made, oldest first.
    """
    today = today or timezone.localdate()
    made: list[Invoice] = []
    with transaction.atomic():
        recurring = RecurringInvoice.objects.select_for_update().get(pk=recurring.pk)
        if not recurring.is_active or recurring.next_date > today:
            return []
        if recurring.end_date and recurring.next_date > recurring.end_date:
            recurring.status = RecurringInvoice.Status.ENDED
            recurring.save()
            return []
        recurring.problem = _blocked(recurring)
        if recurring.problem:
            recurring.status = RecurringInvoice.Status.PAUSED
            recurring.save()
            return []
        ensure_chart(recurring.company)
        while recurring.is_active and recurring.next_date <= today and len(made) < MAX_CATCH_UP:
            made.append(_make_one(recurring, today))
        if recurring.on_due == RecurringInvoice.OnDue.FINALISE:
            for i, invoice in enumerate(made):
                try:
                    made[i] = finalise(invoice, user)
                except PostingError as exc:
                    recurring.problem = f"The last invoice is still a draft: {exc}"[:300]
        recurring.save()
        audit.record(
            "recurring.run",
            obj=recurring,
            summary=f"{recurring}: made {len(made)} invoice{'s' if len(made) != 1 else ''}",
            changes={"invoices": [invoice.pk for invoice in made]},
        )
    return made


def due(company: Company, today: dt.date | None = None) -> list[RecurringInvoice]:
    """Active schedules of a company with an invoice to make.

    Args:
        company: The company.
        today: Reference date (defaults to today).

    Returns:
        The schedules, by date.
    """
    return list(
        RecurringInvoice.objects.filter(
            company=company,
            status=RecurringInvoice.Status.ACTIVE,
            next_date__lte=today or timezone.localdate(),
        )
    )


@dataclass
class JobResult:
    """What the daily job did.

    Attributes:
        invoices: Invoices made.
        failed: Schedules that raised an unexpected error (logged).
        mails: E-mails sent to company owners.
    """

    invoices: int = 0
    failed: list[int] = field(default_factory=list)
    mails: int = 0


def run_all(today: dt.date | None = None) -> JobResult:
    """Make every due invoice of every company; the daily job.

    The list of due schedules is read with the platform bypass; each one then
    runs inside its own account's database context. An error in one schedule
    is logged and doesn't stop the others.

    Args:
        today: Reference date (defaults to today).

    Returns:
        Counts for the log.
    """
    today = today or timezone.localdate()
    result = JobResult()
    with bypass_rls():
        todo = list(
            RecurringInvoice.objects.filter(
                status=RecurringInvoice.Status.ACTIVE, next_date__lte=today
            )
            .order_by("company_id", "next_date", "pk")
            .values_list("account_id", "company_id", "pk")
        )
    made: dict[tuple[int, int], list[tuple[int, list[Invoice]]]] = defaultdict(list)
    for account_id, company_id, pk in todo:
        try:
            with tenant_context(account_id):
                invoices = run_one(RecurringInvoice.objects.get(pk=pk), today)
        except Exception:
            logger.exception("Recurring invoice %s failed", pk)
            result.failed.append(pk)
            continue
        result.invoices += len(invoices)
        made[account_id, company_id].append((pk, invoices))
    for (account_id, company_id), runs in made.items():
        try:
            with tenant_context(account_id):
                result.mails += _notify(company_id, runs)
        except Exception:
            logger.exception("Mail about recurring invoices of company %s failed", company_id)
    return result


def _notify(company_id: int, runs: list[tuple[int, list[Invoice]]]) -> int:
    """E-mail a company's owners which invoices were made and what needs attention.

    Args:
        company_id: The company.
        runs: Schedule id and the invoices it made.

    Returns:
        The number of e-mails; none for demo companies.
    """
    company = Company.objects.select_related("account").get(pk=company_id)
    if company.account.is_demo:
        return 0
    schedules = RecurringInvoice.objects.select_related("contact").in_bulk([pk for pk, _ in runs])
    lines = []
    for pk, invoices in runs:
        schedule = schedules[pk]
        for invoice in invoices:
            state = "draft to check" if invoice.is_draft else f"final, {invoice.number}"
            link = f"{settings.LEDGERAX_SITE_URL}{reverse('sales:detail', args=[invoice.pk])}"
            lines.append(f"- {schedule.name}, {schedule.contact.name}: {state}\n  {link}")
        if schedule.problem:
            lines.append(f"- {schedule.name} needs attention: {schedule.problem}")
    if not lines:
        return 0
    body = "\n".join(
        [
            f"Recurring invoices of {company.name}:",
            "",
            *lines,
            "",
            "Your customers have not received them yet. Open each final invoice and click Send "
            "by e-mail, or save it as PDF and send it yourself.",
        ]
    )
    to = [user.email for user in recipients(company)]
    for address in to:
        send_mail(
            f"Recurring invoices ready for {company.name}",
            body,
            settings.DEFAULT_FROM_EMAIL,
            [address],
        )
    return len(to)


def start(recurring: RecurringInvoice, today: dt.date | None = None) -> RecurringInvoice:
    """Start or resume a schedule.

    Dates that passed while it was paused are skipped, not caught up.

    Args:
        recurring: A paused or ended schedule.
        today: Reference date (defaults to today).

    Returns:
        The active schedule.

    Raises:
        RecurringError: If it can't run or its last day has passed.
    """
    today = today or timezone.localdate()
    with transaction.atomic():
        recurring = RecurringInvoice.objects.select_for_update().get(pk=recurring.pk)
        reason = _blocked(recurring)
        if reason:
            raise RecurringError(f"This can't start yet. {reason}")
        if not recurring.is_active:
            while recurring.next_date < today:
                recurring.next_date = recurring.date_after(recurring.next_date)
        if recurring.end_date and recurring.next_date > recurring.end_date:
            raise RecurringError("There is no invoice date left before the last day.")
        recurring.status = RecurringInvoice.Status.ACTIVE
        recurring.problem = ""
        recurring.save()
    return recurring


def pause(recurring: RecurringInvoice) -> RecurringInvoice:
    """Stop a schedule until it is started again.

    Args:
        recurring: The schedule.

    Returns:
        The paused schedule.
    """
    with transaction.atomic():
        recurring = RecurringInvoice.objects.select_for_update().get(pk=recurring.pk)
        recurring.status = RecurringInvoice.Status.PAUSED
        recurring.save()
    return recurring


def from_document(
    company: Company, contact: Contact, name: str, lines: Iterable[Any], reference: str = ""
) -> RecurringInvoice:
    """Set up a paused schedule with the lines of a quote or invoice.

    It starts next month, on the first; the user checks the dates and starts it.

    Args:
        company: The seller.
        contact: The customer.
        name: Name for the list.
        lines: Lines to copy.
        reference: Customer's reference.

    Returns:
        The paused schedule.
    """
    with transaction.atomic():
        recurring = RecurringInvoice.objects.create(
            account_id=company.account_id,
            company=company,
            contact=contact,
            name=name[:200],
            next_date=add_months(timezone.localdate(), 1, 1),
            reference=reference,
        )
        copy_lines(lines, RecurringLine, {"recurring": recurring})
    return recurring
