"""Reminder drafts: all overdue invoices, and one invoice with the text to send."""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.crm.models import Contact
from ledgerax.outbox.forms import EmailForm
from ledgerax.outbox.services import connected, draft_reminder
from ledgerax.sales import reminders as service
from ledgerax.sales.models import Invoice, InvoiceReminder
from ledgerax.web.access import can_write, company_view, shell
from ledgerax.web.forms import StyledFormMixin


class ReminderForm(StyledFormMixin, forms.ModelForm):
    """The text of a reminder, which the user may change before sending it."""

    class Meta:
        model = InvoiceReminder
        fields = ("level", "language", "status", "subject", "body")


def _invoice(request: HttpRequest, pk: int) -> Invoice:
    """An invoice of the active company.

    Args:
        request: The current request.
        pk: Invoice id.

    Returns:
        The invoice.
    """
    return get_object_or_404(
        Invoice.objects.select_related("contact", "company"),
        company=request.company,  # type: ignore[attr-defined]
        kind=Invoice.Kind.INVOICE,
        pk=pk,
    )


@company_view("invoices")
def reminders(request: HttpRequest) -> HttpResponse:
    """Every overdue invoice with its suggested reminder.

    Args:
        request: GET.

    Returns:
        The Reminder drafts page.
    """
    drafts = [service.draft(i) for i in service.overdue_invoices(request.company)]  # type: ignore[attr-defined]
    context = {
        "drafts": drafts,
        "total": sum(d.amount for d in drafts),
        "can_email": connected(),
    }
    return shell(request, "sales/reminders.html", context, "invoices")


def reminder_page(
    request: HttpRequest, draft: service.Draft, form: EmailForm | None = None
) -> HttpResponse:
    """Show a reminder with the form to send it.

    Args:
        request: The current request.
        draft: The reminder.
        form: The form with errors, after a failed attempt to send.

    Returns:
        The page.
    """
    from ledgerax.outbox.views import compose_context

    mail = draft_reminder(draft)
    context = {
        **compose_context(request, mail, form or EmailForm(draft=mail)),
        "draft": draft,
        "invoice": draft.invoice,
        "levels": InvoiceReminder.Level.choices,
        "languages": Contact.Language.choices,
        # Someone who may only read can still copy the text.
        "can_email": connected() and can_write(request),
    }
    return shell(request, "sales/reminder.html", context, "invoices")


@company_view("invoices")
def reminder(request: HttpRequest, pk: int) -> HttpResponse:
    """The reminder for one invoice, in the chosen tone and language.

    Args:
        request: GET with optional ``level`` (1 to 3) and ``language``.
        pk: Invoice id.

    Returns:
        The page, or a redirect when the invoice isn't overdue.
    """
    invoice = _invoice(request, pk)
    if not service.can_remind(invoice):
        messages.info(request, f"{invoice} isn't overdue, so there is nothing to remind.")
        return redirect("sales:detail", pk)
    level = request.GET.get("level", "")
    language = request.GET.get("language", "")
    draft = service.draft(
        invoice,
        int(level) if level.isdigit() else None,
        language if language in Contact.Language.values else "",
    )
    return reminder_page(request, draft)


@company_view("invoices")
@require_POST
def mark(request: HttpRequest, pk: int) -> HttpResponse:
    """Record a reminder as drafted or sent, with the text as the user left it.

    Args:
        request: POST with ``level``, ``language``, ``status``, ``subject`` and ``body``.
        pk: Invoice id.

    Returns:
        A redirect to the invoice.
    """
    invoice = _invoice(request, pk)
    form = ReminderForm(request.POST)
    if not service.can_remind(invoice):
        messages.error(request, f"{invoice} isn't overdue any more.")
        return redirect("sales:detail", pk)
    if not form.is_valid():
        messages.error(request, "Fill in the subject and the text of the reminder.")
        return redirect("sales:reminder", pk)
    data = form.cleaned_data
    row = service.record(
        service.draft(invoice, data["level"], data["language"]),
        data["status"],
        request.user,  # type: ignore[arg-type]
        subject=data["subject"],
        body=data["body"],
    )
    messages.success(
        request, f"{row.get_level_display()} marked as {row.get_status_display().lower()}."
    )
    return redirect("sales:detail", pk)


@company_view("invoices")
@require_POST
def mark_many(request: HttpRequest) -> HttpResponse:
    """Record the suggested reminder of several invoices at once.

    Args:
        request: POST with ``invoice`` ids and ``status``.

    Returns:
        A redirect to the list.
    """
    status = request.POST.get("status", "")
    if status not in InvoiceReminder.Status.values:
        messages.error(request, "Choose whether you drafted or sent them.")
        return redirect("sales:reminders")
    picked = set(request.POST.getlist("invoice"))
    rows = [
        service.record(service.draft(i), status, request.user)  # type: ignore[arg-type]
        for i in service.overdue_invoices(request.company)  # type: ignore[attr-defined]
        if str(i.pk) in picked
    ]
    if rows:
        plural = "s" if len(rows) > 1 else ""
        messages.success(request, f"{len(rows)} reminder{plural} marked as {status}.")
    else:
        messages.error(request, "Tick at least one invoice.")
    return redirect("sales:reminders")


@company_view("invoices")
@require_POST
def remove(request: HttpRequest, pk: int, reminder_pk: int) -> HttpResponse:
    """Remove a reminder that was marked by mistake.

    Args:
        request: POST.
        pk: Invoice id.
        reminder_pk: Reminder id.

    Returns:
        A redirect to the invoice.
    """
    row = get_object_or_404(_invoice(request, pk).reminders, pk=reminder_pk)
    if hasattr(row, "mail"):
        messages.error(request, "Ledgerax e-mailed this reminder, so it stays on the timeline.")
        return redirect("sales:detail", pk)
    service.remove(row)
    messages.success(request, "Reminder removed from the timeline.")
    return redirect("sales:detail", pk)
