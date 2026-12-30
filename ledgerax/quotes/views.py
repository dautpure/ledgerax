"""Screens for quotes."""

from __future__ import annotations

from urllib.parse import quote as url_quote

from django.contrib import messages
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from ledgerax.books.chart import ensure_chart
from ledgerax.books.tax import contact_rate_map
from ledgerax.catalog.services import sales_picker_data
from ledgerax.core.money import ZERO
from ledgerax.outbox.services import connected
from ledgerax.quotes import services
from ledgerax.quotes.forms import ManualDecisionForm, QuoteForm, QuoteLineFormSet
from ledgerax.quotes.models import Quote
from ledgerax.sales.services import vat_breakdown
from ledgerax.web.access import company_view, shell

#: Status filter tabs on the list page.
TABS = (
    ("", "All"),
    ("draft", "Drafts"),
    ("sent", "Waiting"),
    ("expired", "Expired"),
    ("accepted", "To invoice"),
    ("invoiced", "Invoiced"),
    ("declined", "Declined"),
)


def _quotes(request: HttpRequest) -> QuerySet[Quote]:
    """Quotes of the active company.

    Args:
        request: The current request.

    Returns:
        A queryset limited to ``request.company``.
    """
    return Quote.objects.filter(company=request.company).select_related(  # type: ignore[attr-defined]
        "contact", "company", "invoice__contact"
    )


def _with_status(quotes: QuerySet[Quote], status: str) -> QuerySet[Quote]:
    """Apply a status tab.

    Args:
        quotes: The quotes.
        status: A value from :data:`TABS`.

    Returns:
        The filtered quotes; all of them for an unknown value.
    """
    today = timezone.localdate()
    filters = {
        "draft": Q(status=Quote.Status.DRAFT),
        "sent": Q(status=Quote.Status.SENT, valid_until__gte=today),
        "expired": Q(status=Quote.Status.SENT, valid_until__lt=today),
        "accepted": Q(status=Quote.Status.ACCEPTED, invoice__isnull=True),
        "invoiced": Q(invoice__isnull=False),
        "declined": Q(status=Quote.Status.DECLINED),
    }
    return quotes.filter(filters[status]) if status in filters else quotes


@company_view("quotes")
def quotes(request: HttpRequest) -> HttpResponse:
    """List quotes with status tabs and a search box.

    Args:
        request: GET with optional ``status`` and ``q``.

    Returns:
        The list page.
    """
    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    found = _with_status(_quotes(request), status)
    if q:
        found = found.filter(
            Q(number__icontains=q)
            | Q(title__icontains=q)
            | Q(contact__name__icontains=q)
            | Q(reference__icontains=q)
        )
    rows = list(found[:500])
    context = {
        "quotes": rows,
        "tabs": TABS,
        "status": status,
        "q": q,
        "total": sum((r.subtotal for r in rows), start=ZERO),
    }
    return shell(request, "quotes/list.html", context, "quotes")


def _edit(request: HttpRequest, quote: Quote | None) -> HttpResponse:
    """Shared create/edit screen for a draft and its lines.

    Args:
        request: GET or POST; ``send`` in the POST also sends the quote.
        quote: The draft to edit, or None to create one.

    Returns:
        The form, or a redirect to the quote after saving.
    """
    company = request.company  # type: ignore[attr-defined]
    ensure_chart(company)
    initial = {}
    if quote is None:
        if request.GET.get("contact", "").isdigit():
            initial["contact"] = request.GET["contact"]
        last = Quote.objects.filter(company=company).order_by("-id").first()
        if last is not None:
            initial["terms"] = last.terms  # terms rarely change between quotes
    form = QuoteForm(request.POST or None, instance=quote, company=company, initial=initial)
    formset = QuoteLineFormSet(
        request.POST or None, instance=quote or Quote(), form_kwargs={"company": company}
    )
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        with transaction.atomic():
            doc = form.save(commit=False)
            if quote is None:
                doc.company = company
                doc.account_id = company.account_id
            doc.save()
            formset.instance = doc
            formset.save()
            services.recalculate(doc)
        if "send" in request.POST:
            return _send(request, doc)
        messages.success(request, f"{doc} saved.")
        return redirect("quotes:detail", pk=doc.pk)
    customers = form.fields["contact"].queryset  # type: ignore[attr-defined]
    context = {
        "form": form,
        "formset": formset,
        "quote": quote,
        "contact_rates": contact_rate_map(company, customers, "sales"),
        "item_data": sales_picker_data(company),
    }
    return shell(request, "quotes/form.html", context, "quotes")


@company_view("quotes")
def create(request: HttpRequest) -> HttpResponse:
    """Start a new quote.

    Args:
        request: GET (``?contact=<id>`` preselects the customer) or POST.

    Returns:
        The form, or a redirect to the new quote.
    """
    return _edit(request, None)


@company_view("quotes")
def edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Edit a draft quote.

    Args:
        request: GET or POST.
        pk: Quote id.

    Returns:
        The form; other quotes redirect to their detail page.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    if not quote.is_draft:
        messages.info(request, f"{quote} was sent. Click Change to edit it.")
        return redirect("quotes:detail", pk=pk)
    return _edit(request, quote)


def _mailto(quote: Quote, link: str) -> str:
    """A ``mailto:`` link that opens the user's own mail program with the quote's link.

    Args:
        quote: A sent quote.
        link: The client's web link.

    Returns:
        The URL, with subject and text filled in.
    """
    subject = f"Quote {quote.number}: {quote.title}"
    body = (
        f"Hello,\n\nHere is our quote {quote.number} for {quote.title}.\n"
        f"You can read and accept it online until {quote.valid_until:%d-%m-%Y}:\n\n{link}\n\n"
        f"Kind regards,\n{quote.company.name}"
    )
    address = url_quote(quote.contact.email, safe="@")
    body = body.replace("\n", "\r\n")
    return f"mailto:{address}?subject={url_quote(subject)}&body={url_quote(body)}"


@company_view("quotes")
def detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show a quote with its link, status and the client's decision.

    Args:
        request: The current request.
        pk: Quote id.

    Returns:
        The detail page.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    lines = list(quote.lines.select_related("tax_rate"))
    link = services.public_url(quote, request) if quote.number and not quote.is_draft else ""
    mails = list(quote.mails.select_related("sent_by"))
    context = {
        "quote": quote,
        "mails": mails,
        "mail_problem": mails[0] if mails and mails[0].has_problem and quote.is_open else None,
        "can_email": connected() and quote.is_open,
        "lines": lines,
        "vat_rows": vat_breakdown(lines),
        "link": link,
        "mailto": _mailto(quote, link) if link else "",
        "decision_form": ManualDecisionForm(),
    }
    return shell(request, "quotes/detail.html", context, "quotes")


@company_view("quotes")
def print_view(request: HttpRequest, pk: int) -> HttpResponse:
    """Printable quote; print to PDF from the browser.

    Args:
        request: The current request.
        pk: Quote id.

    Returns:
        A standalone page without the app shell.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    lines = list(quote.lines.select_related("tax_rate"))
    return render(
        request,
        "quotes/print.html",
        {
            "quote": quote,
            "company": quote.company,
            "lines": lines,
            "vat_rows": vat_breakdown(lines),
        },
    )


def _send(request: HttpRequest, quote: Quote) -> HttpResponse:
    """Send a draft and report the outcome.

    Args:
        request: The current request.
        quote: The draft.

    Returns:
        A redirect to the quote.
    """
    try:
        quote = services.send(quote)
    except services.QuoteError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{quote} is ready. Now send the link to your customer.")
    return redirect("quotes:detail", pk=quote.pk)


@company_view("quotes")
@require_POST
def send(request: HttpRequest, pk: int) -> HttpResponse:
    """Number a draft and open its web link.

    Args:
        request: POST.
        pk: Quote id.

    Returns:
        A redirect to the quote.
    """
    return _send(request, get_object_or_404(_quotes(request), pk=pk))


@company_view("quotes")
@require_POST
def revise(request: HttpRequest, pk: int) -> HttpResponse:
    """Take a sent quote back to draft and open the edit screen.

    Args:
        request: POST.
        pk: Quote id.

    Returns:
        A redirect to the edit screen, or to the quote when it can't change.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    try:
        services.revise(quote)
    except services.QuoteError as exc:
        messages.error(request, str(exc))
        return redirect("quotes:detail", pk=pk)
    messages.info(request, "The customer can't accept until you send the quote again.")
    return redirect("quotes:edit", pk=pk)


@company_view("quotes")
@require_POST
def decide(request: HttpRequest, pk: int) -> HttpResponse:
    """Record a decision the client gave by phone, e-mail or on paper.

    Args:
        request: POST with ``name``, ``note`` and ``decision``.
        pk: Quote id.

    Returns:
        A redirect to the quote.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    form = ManualDecisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter who decided.")
        return redirect("quotes:detail", pk=pk)
    try:
        quote = services.decide(
            quote,
            accept=request.POST.get("decision") == "accept",
            name=form.cleaned_data["name"],
            note=form.cleaned_data["note"],
        )
    except services.QuoteError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"{quote} marked as {quote.get_status_display().lower()}.")
    return redirect("quotes:detail", pk=pk)


@company_view("quotes")
@require_POST
def invoice(request: HttpRequest, pk: int) -> HttpResponse:
    """Turn an accepted quote into a draft invoice.

    Args:
        request: POST.
        pk: Quote id.

    Returns:
        A redirect to the draft invoice.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    try:
        doc = services.to_invoice(quote)
    except services.QuoteError as exc:
        messages.error(request, str(exc))
        return redirect("quotes:detail", pk=pk)
    messages.success(request, f"Draft invoice made from {quote}. Check it and click Finalise.")
    return redirect("sales:detail", pk=doc.pk)


@company_view("quotes")
@require_POST
def copy(request: HttpRequest, pk: int) -> HttpResponse:
    """Copy a quote to a new draft.

    Args:
        request: POST.
        pk: Quote id.

    Returns:
        A redirect to the new draft's edit screen.
    """
    new = services.duplicate(get_object_or_404(_quotes(request), pk=pk))
    messages.success(request, "Copied to a new draft.")
    return redirect("quotes:edit", pk=new.pk)


@company_view("quotes")
@require_POST
def delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Delete a draft that was never sent.

    Args:
        request: POST.
        pk: Quote id.

    Returns:
        A redirect to the list.
    """
    quote = get_object_or_404(_quotes(request), pk=pk)
    if not quote.is_draft or quote.number:
        messages.error(request, "Only a quote that was never sent can be deleted.")
        return redirect("quotes:detail", pk=pk)
    quote.delete()
    messages.success(request, "Draft deleted.")
    return redirect("quotes:list")
