"""Compliance calendar screens: the deadlines list, ticking off, own tasks, settings."""

from __future__ import annotations

import datetime as dt
from typing import Any

from django import forms
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from ledgerax.attachments.services import attachment_counts
from ledgerax.books.year_end import is_owner_business
from ledgerax.compliance.calendar import profile_for, sync_calendar
from ledgerax.compliance.models import ComplianceProfile, ComplianceTask
from ledgerax.core import audit
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.web.access import company_view, shell
from ledgerax.web.forms import DateInput, StyledFormMixin


class TaskForm(StyledFormMixin, forms.ModelForm):
    """Add an own task, such as a one-off final return."""

    class Meta:
        model = ComplianceTask
        fields = ("title", "due_date", "period_label", "detail")
        widgets = {"due_date": DateInput()}
        labels = {"detail": "Notes"}


class ProfileForm(StyledFormMixin, forms.ModelForm):
    """What applies to the company, which decides the generated deadlines."""

    class Meta:
        model = ComplianceProfile
        fields = (
            "runs_payroll",
            "files_icp",
            "has_management_fee",
            "works_for_clients",
            "provisional_vpb",
            "dga_income_tax",
            "provisional_income_tax",
            "insurance_name",
            "insurance_expires_on",
            "reminder_days",
        )
        widgets = {"insurance_expires_on": DateInput()}

    def __init__(self, *args: object, owner: bool = False, **kwargs: object) -> None:
        """Keep only the questions that fit the legal form.

        Args:
            *args: Form arguments.
            owner: True for a sole proprietorship or partnership: it asks
                about the provisional income tax instead of the Vpb and the
                DGA's return.
            **kwargs: Form keyword arguments.
        """
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        drop = ("provisional_vpb", "dga_income_tax") if owner else ("provisional_income_tax",)
        for name in drop:
            del self.fields[name]

    def clean_reminder_days(self) -> str:
        """Keep only whole numbers from 0 to 90.

        Returns:
            The cleaned list, e.g. "14,3".

        Raises:
            forms.ValidationError: If no valid number is left.
        """
        raw = self.cleaned_data["reminder_days"]
        days = sorted(
            {int(p) for p in raw.replace(" ", "").split(",") if p.isdigit() and int(p) <= 90},
            reverse=True,
        )
        if not days:
            raise forms.ValidationError("Enter one or more numbers of days, e.g. 14,3.")
        return ",".join(str(d) for d in days)


def _group(tasks: list[ComplianceTask], today: dt.date) -> list[tuple[str, list[ComplianceTask]]]:
    """Group open tasks into overdue, the next 30 days and later, by month.

    Args:
        tasks: Tasks ordered by due date.
        today: Reference date.

    Returns:
        ``[(heading, tasks), ...]`` without empty groups.
    """
    groups: dict[str, list[ComplianceTask]] = {}
    soon = today + dt.timedelta(days=30)
    for t in tasks:
        if t.is_open and t.due_date < today:
            head = "Overdue"
        elif t.is_open and t.due_date <= soon:
            head = "Next 30 days"
        else:
            head = f"{t.due_date:%B %Y}"
        groups.setdefault(head, []).append(t)
    return list(groups.items())


@company_view("compliance")
def calendar(request: HttpRequest) -> HttpResponse:
    """The compliance calendar of the active company, or of all the user's companies.

    Query parameters: ``scope=all`` for every company the user can open,
    ``show=done`` for finished tasks, ``show=all`` for everything.

    Args:
        request: GET.

    Returns:
        The calendar page.
    """
    company = request.company  # type: ignore[attr-defined]
    tenant = request.tenant  # type: ignore[attr-defined]
    scope = request.GET.get("scope", "")
    show = request.GET.get("show", "open")
    companies = list(tenant.companies) if scope == "all" else [company]
    with system_setup():
        for c in companies:
            sync_calendar(c)
    qs = ComplianceTask.objects.filter(company__in=companies).select_related("company")
    if show == "open":
        qs = qs.filter(status=ComplianceTask.Status.OPEN)
    elif show == "done":
        qs = qs.exclude(status=ComplianceTask.Status.OPEN).order_by("-due_date")
    today = dt.date.today()
    tasks = list(qs)
    counts = attachment_counts(tasks)
    for t in tasks:
        t.attachment_count = counts.get(t.pk, 0)  # type: ignore[attr-defined]
    context: dict[str, Any] = {
        "groups": _group(tasks, today) if show == "open" else [("", tasks)],
        "scope": scope,
        "show": show,
        "today": today,
        "overdue": sum(1 for t in tasks if t.is_open and t.due_date < today),
        "multi": len(tenant.companies) > 1,
        "form": TaskForm(),
    }
    return shell(request, "compliance/calendar.html", context, "compliance")


def _task(request: HttpRequest, pk: int) -> ComplianceTask:
    """A task of a company the user can open (the calendar may show all of them).

    Args:
        request: The current request.
        pk: Task id.

    Returns:
        The task.
    """
    visible = [c.pk for c in request.tenant.companies]  # type: ignore[attr-defined]
    return get_object_or_404(ComplianceTask, pk=pk, company_id__in=visible)


@company_view("compliance")
def task_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """One deadline with its status, notes and the proof attached to it.

    Args:
        request: GET.
        pk: Task id (a task of the active company).

    Returns:
        The task page.
    """
    task = get_object_or_404(ComplianceTask, pk=pk, company=request.company)  # type: ignore[attr-defined]
    context = {"t": task, "today": dt.date.today()}
    return shell(request, "compliance/task.html", context, "compliance")


def _back(request: HttpRequest) -> HttpResponse:
    """Redirect to the calendar view the user came from.

    Args:
        request: The current request.

    Returns:
        A redirect.
    """
    nxt = request.POST.get("next", "")
    if nxt.startswith(reverse("compliance:calendar")):
        return redirect(nxt)
    return redirect("compliance:calendar")


@company_view("compliance")
@require_POST
def task_status(request: HttpRequest, pk: int) -> HttpResponse:
    """Mark a task done, not applicable, or open again.

    Args:
        request: POST with ``status`` (done, skipped or open) and an optional ``note``.
        pk: Task id.

    Returns:
        A redirect back to the calendar.
    """
    task = _task(request, pk)
    status = request.POST.get("status", "done")
    if status not in ComplianceTask.Status.values:
        status = "done"
    task.status = status
    task.done_on = dt.date.today() if status != "open" else None
    task.done_by = request.user if status != "open" else None  # type: ignore[assignment]
    if "note" in request.POST:
        task.note = request.POST["note"].strip()[:200]
    task.save(update_fields=["status", "done_on", "done_by", "note"])
    audit.record(
        "compliance.task", obj=task, summary=f"{task.company}: {task.title} -> {status}"[:300]
    )
    label = {"done": "done", "skipped": "not applicable", "open": "open again"}[status]
    messages.success(request, f"“{task.title}” marked {label}.")
    return _back(request)


@company_view("compliance")
@require_POST
def task_create(request: HttpRequest) -> HttpResponse:
    """Add an own task to the active company's calendar.

    Args:
        request: POST with the task form.

    Returns:
        A redirect back to the calendar.
    """
    company = request.company  # type: ignore[attr-defined]
    form = TaskForm(
        request.POST,
        instance=ComplianceTask(account_id=company.account_id, company=company),
    )
    if form.is_valid():
        form.save()
        messages.success(request, f"“{form.instance.title}” added.")
    else:
        messages.error(request, "Give the task a title and a due date.")
    return _back(request)


@company_view("compliance")
@require_POST
def task_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete an own task (generated tasks can only be marked not applicable).

    Args:
        request: POST.
        pk: Task id.

    Returns:
        A redirect back to the calendar.
    """
    task = _task(request, pk)
    if task.is_custom:
        task.delete()
        messages.success(request, f"“{task.title}” deleted.")
    else:
        messages.error(request, "Generated deadlines can be marked not applicable instead.")
    return _back(request)


@company_view("compliance")
def settings_view(request: HttpRequest) -> HttpResponse:
    """The company's compliance settings.

    Args:
        request: GET, or POST with the settings form.

    Returns:
        The form, or a redirect to the calendar after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    with system_setup():
        profile = profile_for(company)
    form = ProfileForm(request.POST or None, instance=profile, owner=is_owner_business(company))
    if request.method == "POST" and form.is_valid():
        form.save()
        sync_calendar(company)
        messages.success(request, "Compliance settings saved; the calendar is updated.")
        return redirect("compliance:calendar")
    return shell(request, "compliance/settings.html", {"form": form}, "compliance")
