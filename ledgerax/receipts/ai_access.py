"""Which accounts have AI reading of receipts, and how they get it.

AI reading is off for every account until the platform admin switches it on
and picks a model (``Account.receipt_ai_model``). Customers can't switch it on
or see the model; the receipt inbox tells them it exists and lets them ask for
it, which files a service request. ``LEDGERAX_RECEIPT_AI`` is the main switch
of the whole installation: when that is off, no account has AI reading.
"""

from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ledgerax.modules.models import ServiceRequest
from ledgerax.modules.services import file_request
from ledgerax.receipts.ai_models import BY_CODE, DEFAULT, AiModel
from ledgerax.tenancy.models import Account, Company
from ledgerax.users.models import User


def available() -> bool:
    """Whether this installation can read receipts with AI at all.

    Returns:
        True when ``LEDGERAX_RECEIPT_AI`` is ``bedrock``.
    """
    return settings.LEDGERAX_RECEIPT_AI == "bedrock"


def model_for(account: Account) -> AiModel | None:
    """The model that reads an account's receipts.

    Args:
        account: The customer account.

    Returns:
        The model, or None when AI reading is off for the account or for the
        whole installation.
    """
    return BY_CODE.get(account.receipt_ai_model) if available() else None


def open_request(account: Account) -> ServiceRequest | None:
    """The account's request for AI reading that support has not answered yet.

    Args:
        account: The customer account.

    Returns:
        The oldest open request, or None.
    """
    return (
        ServiceRequest.objects.filter(
            account=account,
            topic=ServiceRequest.Topic.RECEIPT_AI,
            status=ServiceRequest.Status.OPEN,
        )
        .order_by("created_at")
        .first()
    )


def ask(company: Company, user: User) -> ServiceRequest:
    """Ask support to switch AI reading on for the company's account.

    Args:
        company: The company the user works in.
        user: Who asks.

    Returns:
        The new request, or the one that is already open.
    """
    return open_request(company.account) or file_request(
        company,
        user,
        subject="Switch on AI reading of receipts",
        message="Please let AI read the photos and PDFs in our receipt inbox. "
        "This is for all companies in our account.",
        topic=ServiceRequest.Topic.RECEIPT_AI,
    )


def answer_requests(account: Account, by: User | None) -> int:
    """Mark the account's open requests done, after AI reading was switched on.

    Args:
        account: The customer account.
        by: The platform admin.

    Returns:
        How many requests were answered.
    """
    requests = ServiceRequest.objects.filter(
        account=account,
        topic=ServiceRequest.Topic.RECEIPT_AI,
        status=ServiceRequest.Status.OPEN,
    )
    done = 0
    for req in requests:  # One by one, so the audit log records each.
        req.status = ServiceRequest.Status.DONE
        req.answered_by = by
        req.answered_at = timezone.now()
        req.answer = req.answer or (
            "AI reading is switched on. New photos and PDFs are read by themselves; "
            "for receipts already in the inbox, open them and click Read again."
        )
        req.save()
        done += 1
    return done


def switch_on(account: Account, by: User | None) -> None:
    """Switch AI reading on for an account and answer its requests.

    An account that already has it keeps its model.

    Args:
        account: The customer account.
        by: The platform admin.
    """
    with transaction.atomic():
        if account.receipt_ai_model not in BY_CODE:
            account.receipt_ai_model = DEFAULT.code
            account.save(update_fields=["receipt_ai_model"])
        answer_requests(account, by)
