"""Delivery reports from the mail service.

Amazon SES reports what happened to each e-mail. The mail receiver (an AWS
Lambda) posts every report to ``/outbound/events/``, signed like incoming mail
(:mod:`ledgerax.receipts.webhook`) with :data:`SENDER` in place of the
recipients. The e-mail carries the account id as a label, so only that
account's rows are opened (ordinary row-level security, no bypass).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from ledgerax.core.rls import tenant_context
from ledgerax.outbox.models import SentMail
from ledgerax.receipts import inbound
from ledgerax.receipts.webhook import signature_ok

logger = logging.getLogger(__name__)

#: Value of the recipients header in calls with a delivery report.
SENDER = "mail-events"
#: Largest report accepted; real ones are a few kB.
MAX_BYTES = 256 * 1024
Status = SentMail.Status

#: SES bounce subtype -> why, in words for the user.
_REASONS = {
    "NoEmail": "the address doesn't exist",
    "Suppressed": "earlier e-mail to this address bounced",
    "OnAccountSuppressionList": "earlier e-mail to this address bounced or was marked as spam",
    "MailboxFull": "the mailbox is full",
    "MessageTooLarge": "the message is too large for the customer's mail server",
    "ContentRejected": "the customer's mail server refused the content",
    "AttachmentRejected": "the customer's mail server refused the attachment",
}


def _addresses(rows: list[dict[str, Any]]) -> str:
    """The addresses in a report.

    Args:
        rows: SES's recipient objects.

    Returns:
        The addresses, comma-separated, cut to a sensible length.
    """
    return ", ".join(str(row.get("emailAddress", "")) for row in rows)[:300]


def apply(mail: SentMail, event: dict[str, Any]) -> bool:
    """Update an e-mail with one report. Reports can come twice and in any order.

    Args:
        mail: The e-mail, locked.
        event: The SES event.

    Returns:
        True when something changed.
    """
    kind = event.get("eventType")
    before = (mail.status, mail.problem)
    if kind == "Delivery":
        mail.delivered_at = mail.delivered_at or timezone.now()
        # A bounce of one of the recipients stays visible. Without a provider id
        # the "failure" was only that we never got an answer when sending.
        if mail.status in {Status.SENDING, Status.SENT} or (
            mail.status == Status.FAILED and not mail.provider_id
        ):
            mail.status, mail.problem = Status.DELIVERED, ""
    elif kind == "Bounce":
        bounce = event.get("bounce") or {}
        subtype = bounce.get("bounceSubType", "")
        permanent = bounce.get("bounceType") == "Permanent"
        # After a delivery, a temporary bounce is an out-of-office or similar answer.
        if subtype == "AutoReply" or (not permanent and mail.status == Status.DELIVERED):
            return False
        who = _addresses(bounce.get("bouncedRecipients") or []) or mail.to
        why = _REASONS.get(subtype, "the customer's mail server refused it")
        advice = "Check the address and send it again." if permanent else "Try again later."
        mail.status = Status.FAILED
        mail.problem = f"The e-mail to {who} was not delivered: {why}. {advice}"
        mail.dismissed = False
    elif kind == "Reject":
        mail.status = Status.FAILED
        mail.problem = "The mail service refused the e-mail because of its content."
    elif kind == "Complaint":
        mail.status = Status.SPAM
        mail.problem = (
            "The customer marked this e-mail as spam. Contact them another way before you send "
            "more e-mail."
        )
    elif kind == "DeliveryDelay" and mail.status in {Status.SENDING, Status.SENT}:
        mail.problem = "Delivery is delayed. The mail service keeps trying."
    else:
        return False
    if not mail.provider_id:
        mail.provider_id = str((event.get("mail") or {}).get("messageId", ""))[:100]
    mail.save(update_fields=["status", "problem", "dismissed", "delivered_at", "provider_id"])
    return before != (mail.status, mail.problem)


def handle(event: dict[str, Any]) -> bool:
    """Find the e-mail a report is about and update it.

    Args:
        event: The SES event.

    Returns:
        True when it is one of our e-mails; False for a test or a deleted one.
    """
    info = event.get("mail") or {}
    tags = info.get("tags") or {}
    try:
        account_id, mail_id = int(tags["account"][0]), int(tags["mail"][0])
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    with tenant_context(account_id), transaction.atomic():
        mail = (
            SentMail.objects.select_for_update().filter(account_id=account_id, pk=mail_id).first()
        )
        if mail is None or (mail.provider_id and mail.provider_id != info.get("messageId")):
            return False
        apply(mail, event)
    return True


@csrf_exempt
@require_POST
def mail_events(request: HttpRequest) -> JsonResponse:
    """Take in one delivery report.

    Args:
        request: POST with the SES event as JSON and the signature headers.

    Returns:
        Whether it was about a known e-mail; 403 for a bad signature, 404 when
        no receiver is configured. An error makes the receiver try again later.
    """
    if not inbound.connected():
        return JsonResponse({"error": "not configured"}, status=404)
    body = request.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        return JsonResponse({"error": "too large"}, status=413)
    if request.headers.get("X-Ledgerax-Recipients") != SENDER or not signature_ok(request, body):
        logger.warning("Delivery report refused: bad or old signature")
        return JsonResponse({"error": "bad signature"}, status=403)
    try:
        event = json.loads(body)
    except ValueError:
        event = None
    return JsonResponse({"handled": isinstance(event, dict) and handle(event)})
