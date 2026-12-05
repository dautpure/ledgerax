"""E-mail reminders for compliance deadlines, sent by a daily job.

For every real (non-demo) company the job first refreshes the calendar, then
looks for open tasks that reached one of the company's reminder days (14 and
3 days before by default) or became overdue in the last week. Each task is reminded once per
reminder day, and once when overdue, even if the job missed a day. Every
recipient gets one e-mail listing all their tasks.

Recipients are the company's owners and the account's customer admins.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

from django.conf import settings
from django.core.mail import send_mail

from ledgerax.compliance.calendar import profile_for, sync_calendar
from ledgerax.compliance.models import ComplianceTask
from ledgerax.core import audit
from ledgerax.core.rls import bypass_rls
from ledgerax.tenancy.models import AccountUser, Company, Membership
from ledgerax.users.models import User

#: Marker stored in ``reminders_sent`` once the overdue reminder went out.
OVERDUE = "overdue"
#: An overdue reminder is only sent within this many days after the deadline.
OVERDUE_GRACE_DAYS = 7


def recipients(company: Company) -> list[User]:
    """Who gets reminders for a company.

    Args:
        company: The company.

    Returns:
        Active owners of the company and customer admins of its account.
    """
    owner_ids = Membership.objects.filter(company=company, role=Membership.Role.OWNER).values_list(
        "user_id", flat=True
    )
    admin_ids = AccountUser.objects.filter(
        account_id=company.account_id, is_admin=True
    ).values_list("user_id", flat=True)
    return list(
        User.objects.filter(pk__in={*owner_ids, *admin_ids}, is_active=True).order_by("email")
    )


def due_marker(task: ComplianceTask, offsets: list[int], today: dt.date) -> int | str | None:
    """Which reminder, if any, a task needs today.

    Args:
        task: An open task.
        offsets: Reminder days, largest first.
        today: Reference date.

    Returns:
        The reminder day (e.g. 3) or :data:`OVERDUE`, or None when no
        reminder is due.
    """
    left = task.days_left(today)
    sent = set(task.reminders_sent or [])
    if left < 0:
        # Only freshly missed deadlines: old ones (e.g. from before the company
        # used Ledgerax) are shown on the calendar but not mailed.
        recent = left >= -OVERDUE_GRACE_DAYS
        return OVERDUE if recent and OVERDUE not in sent else None
    reached = [o for o in offsets if left <= o]
    if not reached:
        return None
    nearest = min(reached)
    return None if nearest in sent else nearest


def _line(task: ComplianceTask, today: dt.date) -> str:
    """One task as a line of the e-mail.

    Args:
        task: The task.
        today: Reference date.

    Returns:
        The text.
    """
    left = task.days_left(today)
    when = (
        f"overdue since {task.due_date:%d-%m-%Y}"
        if left < 0
        else "due today"
        if left == 0
        else f"due {task.due_date:%d-%m-%Y} (in {left} day{'s' if left != 1 else ''})"
    )
    text = f"- {task.company.name}: {task.title}, {when}"
    if task.link:
        text += f"\n  {settings.LEDGERAX_SITE_URL}{task.link}"
    return text


def send_reminders(today: dt.date | None = None) -> int:
    """Refresh every calendar and e-mail the reminders that are due.

    Runs as platform work (all accounts), so it uses the RLS bypass.

    Args:
        today: Reference date (defaults to today).

    Returns:
        The number of e-mails sent.
    """
    today = today or dt.date.today()
    per_user: dict[int, list[ComplianceTask]] = defaultdict(list)
    users: dict[int, User] = {}
    with bypass_rls():
        companies = Company.objects.filter(account__is_demo=False).select_related("account")
        for company in companies:
            sync_calendar(company, today)
            offsets = profile_for(company).reminder_offsets
            due: list[ComplianceTask] = []
            for task in ComplianceTask.objects.filter(
                company=company, status=ComplianceTask.Status.OPEN
            ).select_related("company"):
                marker = due_marker(task, offsets, today)
                if marker is None:
                    continue
                sent = set(task.reminders_sent or [])
                sent |= {o for o in offsets if task.days_left(today) <= o}
                if marker == OVERDUE:
                    sent.add(OVERDUE)
                task.reminders_sent = sorted(sent, key=str)
                task.save(update_fields=["reminders_sent"])
                due.append(task)
            if not due:
                continue
            for user in recipients(company):
                users[user.pk] = user
                per_user[user.pk].extend(due)
        count = 0
        for pk, tasks in per_user.items():
            user = users[pk]
            tasks.sort(key=lambda t: (t.due_date, t.company.name))
            body = "\n\n".join(
                [
                    f"Hello {user.get_short_name() or user.email},",
                    "These compliance deadlines need your attention:",
                    "\n".join(_line(t, today) for t in tasks),
                    "Mark a task done in the compliance calendar once it is handled. "
                    "Ledgerax prepares the figures; filing with the Belastingdienst and the KvK "
                    "is done by you or your accountant.",
                ]
            )
            send_mail(
                f"Ledgerax: {len(tasks)} deadline{'s' if len(tasks) != 1 else ''} coming up",
                body,
                None,
                [user.email],
            )
            count += 1
        if count:
            audit.record("compliance.reminders", summary=f"Sent {count} reminder e-mails")
    return count
