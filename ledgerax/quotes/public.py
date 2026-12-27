"""The page where a client reads a quote and accepts or declines it, without a login.

The link holds the account id and a 256-bit secret. The view opens only that
account's rows (ordinary row-level security, no platform bypass) and finds
the quote by its secret. Drafts are never shown.
"""

from __future__ import annotations

import logging

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache

from ledgerax.core.audit import client_ip
from ledgerax.core.rls import tenant_context
from ledgerax.quotes import services
from ledgerax.quotes.forms import PublicAcceptForm, PublicDeclineForm
from ledgerax.quotes.models import Quote
from ledgerax.sales.services import vat_breakdown
from ledgerax.tenancy.models import AccountUser

logger = logging.getLogger(__name__)


def _private(response: HttpResponse) -> HttpResponse:
    """Keep the page out of search engines and the link out of other sites' logs.

    Args:
        response: The response.

    Returns:
        The same response with the headers set.
    """
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "same-origin"
    return response


def _gone(request: HttpRequest) -> HttpResponse:
    """The page for a link that leads nowhere.

    Args:
        request: The current request.

    Returns:
        A 404 page that says nothing about why.
    """
    return _private(render(request, "quotes/public_missing.html", status=404))


@never_cache
def quote_page(request: HttpRequest, key: str) -> HttpResponse:
    """Show a sent quote to the client and take their decision.

    Args:
        request: GET, or POST with ``decision`` (``accept`` or ``decline``).
        key: Account id and secret from the link.

    Returns:
        The page, a redirect back to it after a decision, or a 404 page.
    """
    parsed = services.parse_link_key(key)
    if parsed is None:
        return _gone(request)
    account_id, token = parsed
    with tenant_context(account_id):
        quote = (
            Quote.objects.select_related("company__account", "contact")
            .filter(account_id=account_id, token=token)
            .first()
        )
        if quote is None or not quote.number:
            return _gone(request)
        return _private(_page(request, quote))


def _page(request: HttpRequest, quote: Quote) -> HttpResponse:
    """Render or decide a quote, inside its account's database context.

    Args:
        request: The current request.
        quote: The quote.

    Returns:
        The page or a redirect.
    """
    initial = {"version": quote.version}
    accept = PublicAcceptForm(initial=initial, prefix="accept")
    decline = PublicDeclineForm(initial=initial, prefix="decline")
    problem = ""
    own_account = getattr(request.tenant, "account", None)  # type: ignore[attr-defined]
    # A colleague of the seller sees what the client sees, but can't sign for them. That
    # includes an accountant who has another customer's books open at the moment.
    preview = (own_account is not None and own_account.pk == quote.account_id) or (
        AccountUser.objects.filter(account_id=quote.account_id, user=request.user.pk).exists()
    )
    if request.method == "POST" and preview:
        problem = "You are signed in at the seller, so you can't answer for the customer here."
    elif request.method == "POST":
        accepting = request.POST.get("decision") == "accept"
        form: PublicAcceptForm | PublicDeclineForm
        if accepting:
            form = accept = PublicAcceptForm(request.POST, prefix="accept")
        else:
            form = decline = PublicDeclineForm(request.POST, prefix="decline")
        if form.is_valid():
            data = form.cleaned_data
            try:
                quote = services.decide(
                    quote,
                    accept=accepting,
                    name=data["name"],
                    note=data["note"],
                    version=data["version"],
                    ip=client_ip(request),
                )
            except services.QuoteError as exc:
                problem = str(exc)
                quote.refresh_from_db()
                initial = {"version": quote.version}
                accept = PublicAcceptForm(initial=initial, prefix="accept")
                decline = PublicDeclineForm(initial=initial, prefix="decline")
            else:
                link = request.build_absolute_uri(reverse("quotes:detail", args=[quote.pk]))
                try:
                    services.notify_seller(quote, link)
                except Exception:
                    # The decision is saved; a mail problem must not hide that from the client.
                    logger.exception("Mail about quote %s failed", quote.pk)
                return redirect("quotes:public", quote.link_key)
    elif quote.is_open and quote.opened_at is None and not request.user.is_authenticated:
        quote.opened_at = timezone.now()
        quote.save(update_fields=["opened_at"])
    lines = list(quote.lines.select_related("tax_rate"))
    return render(
        request,
        "quotes/public.html",
        {
            "quote": quote,
            "company": quote.company,
            "lines": lines,
            "vat_rows": vat_breakdown(lines),
            "accept": accept,
            "decline": decline,
            "problem": problem,
            "preview": preview,
        },
    )
