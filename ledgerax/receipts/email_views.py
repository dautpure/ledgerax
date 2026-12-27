"""Screens for receipts by e-mail: the company's address and the mails that arrived."""

from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from ledgerax.receipts import inbound
from ledgerax.receipts.models import InboundEmail
from ledgerax.receipts.sample_mail import sample_mail
from ledgerax.tenancy.impersonation import system_setup
from ledgerax.tenancy.models import Company
from ledgerax.web.access import company_view, shell


def test_enabled() -> bool:
    """Whether the test button is shown (demo tools on, never in production).

    Returns:
        True on development and staging.
    """
    return bool(settings.LEDGERAX_DEMO_TOOLS_ENABLED) and settings.LEDGERAX_ENV != "prod"


def shown_address(company: Company) -> str:
    """The company's receipt address for a screen, made on first use.

    Args:
        company: The company.

    Returns:
        The address, or an empty text when e-mail is not set up here.
    """
    if not inbound.enabled():
        return ""
    with system_setup():
        return inbound.full_address(inbound.address_for(company))


@company_view("receipts")
def address(request: HttpRequest) -> HttpResponse:
    """Show the company's receipt address and the mails that arrived.

    Args:
        request: GET.

    Returns:
        The page.

    Raises:
        Http404: When e-mail is not set up on this installation.
    """
    company: Company = request.company  # type: ignore[attr-defined]
    shown = shown_address(company)
    if not shown:
        raise Http404
    mails = InboundEmail.objects.filter(company=company).prefetch_related("receipts")
    context = {
        "address": shown,
        "connected": inbound.connected(),
        "test_enabled": test_enabled(),
        "mails": mails[:100],
    }
    return shell(request, "receipts/email.html", context, "receipts")


@company_view("receipts")
@require_POST
def new_address(request: HttpRequest) -> HttpResponse:
    """Replace the company's address; the old one stops working.

    Args:
        request: POST.

    Returns:
        A redirect to the address page.
    """
    if not inbound.enabled():
        raise Http404
    inbound.replace_address(request.company)  # type: ignore[attr-defined]
    messages.success(
        request, "New address made. The old one no longer works: update your forwarding rules."
    )
    return redirect("receipts:email")


@company_view("receipts")
@require_POST
def send_test(request: HttpRequest) -> HttpResponse:
    """Put a made-up supplier mail through the same steps as a real one.

    Args:
        request: POST with optional ``unknown`` to send it from a stranger.

    Returns:
        A redirect to the inbox.

    Raises:
        Http404: In production, or when e-mail is not set up.
    """
    if not test_enabled() or not inbound.enabled():
        raise Http404
    to = shown_address(request.company)  # type: ignore[attr-defined]
    stranger = "Kantoorplus <facturen@kantoorplus.test>"
    sender = stranger if request.POST.get("unknown") else request.user.email  # type: ignore[union-attr]
    inbound.ingest(sample_mail(sender, to), [to], is_test=True)
    messages.success(request, "Test e-mail received. Its e-invoice is in the inbox to review.")
    return redirect("receipts:inbox")
