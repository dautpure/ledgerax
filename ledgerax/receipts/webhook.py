"""The web address the mail receiver delivers e-mails to.

The receiver (an AWS Lambda behind Amazon SES) sends the raw mail as the
request body with three headers:

* ``X-Ledgerax-Recipients``: the addresses it was delivered to, comma-separated;
* ``X-Ledgerax-Timestamp``: seconds since 1970;
* ``X-Ledgerax-Signature``: HMAC-SHA256 over timestamp, recipients and body
  with the shared secret ``LEDGERAX_INBOUND_EMAIL_SECRET`` (:func:`sign`).

Requests without a valid, recent signature are refused. Any 2xx answer means
"done, don't send again", also when the address is unknown or the mail holds
no receipt; an error makes the receiver try again later, which is safe because
a mail is handled once.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time

from django.conf import settings
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from ledgerax.receipts import inbound

logger = logging.getLogger(__name__)

#: Largest mail accepted; Amazon SES itself stops at 40 MB.
MAX_MAIL_BYTES = 40 * 1024 * 1024
#: How old a signature may be, in seconds.
MAX_AGE = 300


def sign(secret: str, timestamp: str, recipients: str, body: bytes) -> str:
    """Sign a delivery.

    Args:
        secret: The shared secret.
        timestamp: Value of the timestamp header.
        recipients: Value of the recipients header.
        body: The raw mail.

    Returns:
        Hex HMAC-SHA256.
    """
    digest = hashlib.sha256(body).hexdigest()
    text = f"{timestamp}\n{recipients}\n{digest}"
    return hmac.new(secret.encode(), text.encode(), hashlib.sha256).hexdigest()


def _signature_ok(request: HttpRequest, body: bytes) -> bool:
    """Whether a request was signed by the mail receiver a moment ago.

    Args:
        request: The request.
        body: Its body.

    Returns:
        True when the signature is right and recent.
    """
    timestamp = request.headers.get("X-Ledgerax-Timestamp", "")
    if not (timestamp.isascii() and timestamp.isdigit()):
        return False
    if abs(time.time() - int(timestamp)) > MAX_AGE:
        return False
    recipients = request.headers.get("X-Ledgerax-Recipients", "")
    expected = sign(settings.LEDGERAX_INBOUND_EMAIL_SECRET, timestamp, recipients, body)
    given = request.headers.get("X-Ledgerax-Signature", "")
    return hmac.compare_digest(expected.encode(), given.encode())


@csrf_exempt
@require_POST
def inbound_email(request: HttpRequest) -> JsonResponse:
    """Take in one e-mail from the mail receiver.

    Args:
        request: POST with the raw mail as body and the signature headers.

    Returns:
        How many companies it was filed for and how many receipts it gave;
        403 for a bad signature, 404 when no receiver is configured, 413 when
        the mail is too large.
    """
    if not inbound.connected():
        return JsonResponse({"error": "not configured"}, status=404)
    # Read the stream: request.body stops at Django's 2.5 MB form limit.
    body = request.read(MAX_MAIL_BYTES + 1)
    if len(body) > MAX_MAIL_BYTES:
        return JsonResponse({"error": "too large"}, status=413)
    if not _signature_ok(request, body):
        logger.warning("Inbound e-mail refused: bad or old signature")
        return JsonResponse({"error": "bad signature"}, status=403)
    recipients = request.headers.get("X-Ledgerax-Recipients", "").split(",")
    records = inbound.ingest(body, recipients)
    receipts = sum(r.files_added for r in records)
    logger.info("Inbound e-mail: %s companies, %s receipts", len(records), receipts)
    return JsonResponse({"companies": len(records), "receipts": receipts})
