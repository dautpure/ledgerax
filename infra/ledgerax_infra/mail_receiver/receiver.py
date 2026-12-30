"""Hands incoming e-mail from Amazon SES to Ledgerax (AWS Lambda).

SES stores the raw mail in S3 and announces it on an SNS topic; the topic
fills an SQS queue that calls this function with one mail at a time. The
function signs the mail and posts it to ``/inbound/email/`` of the app (see
``ledgerax/receipts/webhook.py``).

A mail with spam or a virus is not passed on. When the app doesn't take the
mail (asleep, being deployed, an error) the function fails, and SQS offers the
mail again later. Taking a mail twice is safe: the app files it once.

:func:`events_handler` does the same for the reports SES makes about e-mail the
app sent (delivered, bounced, marked as spam): it posts each one to
``/outbound/events/`` (see ``ledgerax/outbox/events.py``).

Only the standard library and boto3, which the Lambda runtime has. Logs hold
message ids, never addresses or content.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from typing import Any

#: Seconds to wait for the app to take a mail.
TIMEOUT = 50
#: Takes the place of the recipients in calls with a delivery report.
EVENTS_SENDER = "mail-events"
_secret: str | None = None


class NotTakenError(Exception):
    """The app didn't take the mail; SQS must offer it again."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Treat a redirect as a failure.

    A sleeping staging redirects to its Wake page, which answers 200. Following
    it would look like the mail was taken.
    """

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        """Refuse to follow.

        Args:
            *args: The redirect (unused).
            **kwargs: The redirect (unused).
        """
        return None


def _client(name: str) -> Any:
    """An AWS client.

    Args:
        name: Service name, e.g. ``s3``.

    Returns:
        The client.
    """
    import boto3

    return boto3.client(name)


def secret(*, fresh: bool = False) -> str:
    """The secret shared with the app, kept between calls.

    Args:
        fresh: Read it again, after it was changed.

    Returns:
        The secret.
    """
    global _secret
    if _secret is None or fresh:
        answer = _client("secretsmanager").get_secret_value(SecretId=os.environ["SECRET_ARN"])
        _secret = str(answer["SecretString"])
    return _secret


def read_mail(bucket: str, key: str) -> bytes:
    """Read a raw mail from S3.

    Args:
        bucket: Bucket name.
        key: Object key.

    Returns:
        The mail.
    """
    body: bytes = _client("s3").get_object(Bucket=bucket, Key=key)["Body"].read()
    return body


def signed_headers(key: str, recipients: str, body: bytes, now: float) -> dict[str, str]:
    """The headers the app checks.

    Args:
        key: The shared secret.
        recipients: Addresses, comma-separated.
        body: The raw mail.
        now: Seconds since 1970.

    Returns:
        The headers.
    """
    timestamp = str(int(now))
    text = f"{timestamp}\n{recipients}\n{hashlib.sha256(body).hexdigest()}"
    return {
        "Content-Type": "message/rfc822",
        "X-Ledgerax-Recipients": recipients,
        "X-Ledgerax-Timestamp": timestamp,
        "X-Ledgerax-Signature": hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest(),
    }


def post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
    """Post to the app without following redirects.

    Args:
        url: The app's inbound address.
        headers: Request headers.
        body: The raw mail.

    Returns:
        Status code and answer; status 0 when the app can't be reached.
    """
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.read(10_000)
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except OSError:
        return 0, b""


def _taken(status: int, answer: bytes, marker: str) -> bool:
    """Whether the answer really came from the app's endpoint.

    Args:
        status: HTTP status.
        answer: The body.
        marker: A key only that endpoint's answer has.

    Returns:
        True for a 2xx answer with the endpoint's own JSON.
    """
    if not 200 <= status < 300:
        return False
    try:
        data = json.loads(answer)
    except ValueError:
        return False
    return isinstance(data, dict) and marker in data


def hand_over(url: str, recipients: str, body: bytes, marker: str) -> None:
    """Sign something and post it to the app.

    Args:
        url: The app's address for it.
        recipients: Value of the recipients header.
        body: What to post.
        marker: A key of the answer that shows the app took it.

    Raises:
        NotTakenError: When the app didn't take it.
    """
    status = 0
    for fresh in (False, True):  # once more with a fresh secret, in case it was changed
        headers = signed_headers(secret(fresh=fresh), recipients, body, time.time())
        status, answer = post(url, headers, body)
        if _taken(status, answer, marker):
            return
        if status != 403:
            break
    raise NotTakenError(f"The app answered {status}")


def deliver(notice: dict[str, Any]) -> str:
    """Pass one mail on to the app.

    Args:
        notice: The SES notification.

    Returns:
        What happened: ``taken``, ``refused`` (spam or virus) or ``ignored``
        (not a stored mail, or no usable address).

    Raises:
        NotTakenError: When the app didn't take it.
    """
    receipt = notice.get("receipt") or {}
    action = receipt.get("action") or {}
    if notice.get("notificationType") != "Received" or action.get("type") != "S3":
        return "ignored"  # e.g. the test message SES sends when the rule is made
    verdicts = [(receipt.get(v) or {}).get("status") for v in ("spamVerdict", "virusVerdict")]
    if "FAIL" in verdicts:
        return "refused"
    recipients = ",".join(r for r in receipt.get("recipients", []) if r.isascii() and "," not in r)
    if not recipients:
        return "ignored"
    body = read_mail(action["bucketName"], action["objectKey"])
    hand_over(os.environ["INBOUND_URL"], recipients, body, "companies")
    return "taken"


def handler(event: dict[str, Any], context: object) -> None:
    """Lambda entry point.

    Args:
        event: SQS event with one SES notification.
        context: Lambda context (unused).
    """
    for record in event["Records"]:
        notice = json.loads(record["body"])
        mail_id = (notice.get("mail") or {}).get("messageId", "-")
        try:
            result = deliver(notice)
        except NotTakenError as exc:
            print(json.dumps({"mail": mail_id, "result": "later", "why": str(exc)}))
            raise
        print(json.dumps({"mail": mail_id, "result": result}))


def events_handler(event: dict[str, Any], context: object) -> None:
    """Lambda entry point for delivery reports.

    Args:
        event: SQS event with one SES sending event.
        context: Lambda context (unused).
    """
    for record in event["Records"]:
        body = record["body"].encode()
        try:
            report = json.loads(body)
        except ValueError:
            report = {}
        if "eventType" not in report:
            continue  # the test message SES sends when the reports are switched on
        log = {"mail": (report.get("mail") or {}).get("messageId", "-"), "is": report["eventType"]}
        try:
            hand_over(os.environ["EVENTS_URL"], EVENTS_SENDER, body, "handled")
        except NotTakenError as exc:
            print(json.dumps({**log, "result": "later", "why": str(exc)}))
            raise
        print(json.dumps({**log, "result": "taken"}))
