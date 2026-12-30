"""Screens to check and send an e-mail, and the list of what was sent."""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from ledgerax.core import audit
from ledgerax.crm.models import Contact
from ledgerax.outbox import services
from ledgerax.outbox.forms import EmailForm
from ledgerax.outbox.models import SentMail
from ledgerax.quotes.models import Quote
from ledgerax.quotes.services import public_url
from ledgerax.sales import reminders
from ledgerax.sales.models import Invoice, InvoiceReminder
from ledgerax.web.access import can_write, company_view, shell


def compose_context(request: HttpRequest, draft: services.Draft, form: EmailForm) -> dict[str, Any]:
    """What every screen with an e-mail form needs.

    Args:
        request: The current request.
        draft: The e-mail.
        form: Its form.

    Returns:
        Template context.
    """
    address = str(form["to"].value() or "")
    return {
        "mail": draft,
        "mail_form": form,
        "reply_to": services.reply_address(draft.company, request.user),  # type: ignore[arg-type]
        "sender": draft.company.name,
        "redirect_to": settings.LEDGERAX_EMAIL_REDIRECT_TO,
        "failed_before": services.earlier_failure(draft.company, address) if address else None,
    }


def _back(draft: services.Draft) -> HttpResponse:
    """Go to the document an e-mail is about.

    Args:
        draft: The e-mail.

    Returns:
        A redirect.
    """
    name = "quotes:detail" if isinstance(draft.document, Quote) else "sales:detail"
    return redirect(name, pk=draft.document.pk)


def _send(request: HttpRequest, draft: services.Draft, form: EmailForm) -> HttpResponse | None:
    """Send a valid form and report the outcome.

    Args:
        request: POST.
        draft: The e-mail.
        form: The bound form.

    Returns:
        A redirect to the document, or None to show the form with its errors.
    """
    if not form.is_valid():
        return None
    data = form.cleaned_data
    try:
        mail = services.send(
            draft,
            to=data["to"],
            cc=data["cc"],
            subject=data["subject"],
            body=data["body"],
            copy_to_me=data["copy_to_me"],
            key=data["key"],
            user=request.user,  # type: ignore[arg-type]
        )
    except services.SendError as exc:
        form.add_error(None, str(exc))
        return None
    contact = draft.document.contact
    if data.get("save_address") and not contact.email:
        contact.email = data["to"]
        contact.save(update_fields=["email"])
    if mail.status == SentMail.Status.FAILED:
        messages.error(request, mail.problem)
    elif settings.LEDGERAX_EMAIL_REDIRECT_TO:
        messages.success(
            request,
            f"Test environment: sent to {settings.LEDGERAX_EMAIL_REDIRECT_TO}, not to {mail.to}.",
        )
    else:
        messages.success(request, f"{mail.get_kind_display()} e-mailed to {mail.to}.")
    return _back(draft)


def _language(request: HttpRequest) -> str:
    """The language picked on the screen.

    Args:
        request: The current request.

    Returns:
        ``nl``, ``en`` or empty for the document's own.
    """
    language = request.GET.get("language", "")
    return language if language in Contact.Language.values else ""


def _compose(request: HttpRequest, draft: services.Draft, active: str) -> HttpResponse:
    """Show the e-mail to the user and send it when they click Send.

    Args:
        request: GET with optional ``language``, or POST with the form.
        draft: The suggested e-mail.
        active: Sidebar slug.

    Returns:
        The page or a redirect to the document.

    Raises:
        PermissionDenied: For a user who may only read.
    """
    if not can_write(request):
        raise PermissionDenied("Your role in this company is read-only.")
    posted = request.method == "POST"
    form = EmailForm(request.POST if posted else None, draft=draft)
    if posted:
        answer = _send(request, draft, form)
        if answer is not None:
            return answer
    else:
        reason = services.why_not(draft)
        if reason:
            messages.info(request, reason)
            return _back(draft)
    context = {
        **compose_context(request, draft, form),
        "document": draft.document,
        "languages": Contact.Language.choices,
        "back": _back(draft)["Location"],
        "mails": draft.document.mails.select_related("sent_by"),
    }
    return shell(request, "outbox/compose.html", context, active)


@company_view("invoices")
def invoice(request: HttpRequest, pk: int) -> HttpResponse:
    """Check and send the e-mail with an invoice or credit note.

    Args:
        request: GET or POST.
        pk: Invoice id.

    Returns:
        The page or a redirect to the invoice.
    """
    doc = get_object_or_404(
        Invoice.objects.select_related("contact", "company__account", "credited_invoice"),
        company=request.company,  # type: ignore[attr-defined]
        pk=pk,
    )
    active = "credit-notes" if doc.is_credit_note else "invoices"
    return _compose(request, services.draft_invoice(doc, _language(request)), active)


@company_view("quotes")
def quote(request: HttpRequest, pk: int) -> HttpResponse:
    """Check and send the e-mail with a quote's link.

    Args:
        request: GET or POST.
        pk: Quote id.

    Returns:
        The page or a redirect to the quote.
    """
    doc = get_object_or_404(
        Quote.objects.select_related("contact", "company__account"),
        company=request.company,  # type: ignore[attr-defined]
        pk=pk,
    )
    draft = services.draft_quote(doc, public_url(doc, request), _language(request))
    return _compose(request, draft, "quotes")


@company_view("invoices")
@require_POST
def reminder(request: HttpRequest, pk: int) -> HttpResponse:
    """Send the payment reminder as the user left it on the reminder screen.

    Args:
        request: POST with the e-mail form, ``level`` and ``language``.
        pk: Invoice id.

    Returns:
        A redirect to the invoice, or the reminder screen with the errors.
    """
    from ledgerax.sales.reminder_views import reminder_page

    doc = get_object_or_404(
        Invoice.objects.select_related("contact", "company__account"),
        company=request.company,  # type: ignore[attr-defined]
        kind=Invoice.Kind.INVOICE,
        pk=pk,
    )
    level = request.POST.get("level", "")
    language = request.POST.get("language", "")
    if level not in {str(v) for v in InvoiceReminder.Level.values}:
        level = ""
    if language not in Contact.Language.values:
        language = ""
    found = reminders.draft(doc, int(level) if level else None, language)
    draft = services.draft_reminder(found)
    form = EmailForm(request.POST, draft=draft)
    return _send(request, draft, form) or reminder_page(request, found, form)


@company_view("invoices")
def sent(request: HttpRequest) -> HttpResponse:
    """List the e-mails sent to customers, or only those with a problem.

    Args:
        request: GET with optional ``show=problems``.

    Returns:
        The Sent e-mails page.
    """
    company = request.company  # type: ignore[attr-defined]
    only_problems = request.GET.get("show") == "problems"
    rows: Any
    if only_problems:
        rows = services.problems(company)
    else:
        rows = SentMail.objects.filter(company=company).select_related(
            "invoice__contact", "quote__contact", "sent_by"
        )[:500]
    context = {"mails": rows, "only_problems": only_problems}
    return shell(request, "outbox/list.html", context, "invoices")


@company_view("invoices")
@require_POST
def handled(request: HttpRequest, pk: int) -> HttpResponse:
    """Stop warning about an e-mail that didn't arrive.

    Args:
        request: POST.
        pk: E-mail id.

    Returns:
        A redirect to the document.
    """
    mail = get_object_or_404(SentMail, company=request.company, pk=pk)  # type: ignore[attr-defined]
    mail.dismissed = True
    mail.save(update_fields=["dismissed"])
    audit.record(
        "quote.email_handled" if mail.quote_id else "invoice.email_handled",
        obj=mail.document,
        summary=f"Marked the failed e-mail to {mail.to} as handled",
    )
    messages.success(request, "Marked as handled.")
    name = "quotes:detail" if mail.quote_id else "sales:detail"
    return redirect(name, pk=mail.document.pk)
