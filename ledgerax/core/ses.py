"""E-mail backend that sends through Amazon SES with the task's own AWS role."""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache
from typing import Any

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail.backends.base import BaseEmailBackend


class TrackedMessage(EmailMessage):
    """A message whose delivery is followed.

    Attributes:
        tags: Labels Amazon SES repeats in every delivery report about the message.
        provider_id: SES's id of the message, set once SES accepted it.
    """

    def __init__(self, *args: Any, tags: dict[str, str] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.tags = tags or {}
        self.provider_id = ""


@cache
def client() -> Any:
    """The SES client, made once per process.

    Returns:
        A boto3 ``sesv2`` client. It never repeats a call by itself, because a
        repeat after a lost answer would mail the customer twice.
    """
    import boto3
    from botocore.config import Config

    return boto3.client(
        "sesv2",
        region_name=settings.LEDGERAX_SES_REGION,
        config=Config(
            connect_timeout=5,
            read_timeout=15,
            retries={"total_max_attempts": 1, "mode": "standard"},
        ),
    )


class SesEmailBackend(BaseEmailBackend):
    """Send each message with the SES API; errors reach the caller."""

    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        """Send the messages one by one.

        Args:
            email_messages: Messages to send.

        Returns:
            The number of messages SES accepted.
        """
        for message in email_messages:
            request: dict[str, Any] = {
                # Every recipient is named here: BCC is not in the message itself.
                "Destination": {
                    "ToAddresses": list(message.to),
                    "CcAddresses": list(message.cc),
                    "BccAddresses": list(message.bcc),
                },
                "Content": {"Raw": {"Data": message.message().as_bytes()}},
            }
            if settings.LEDGERAX_SES_CONFIGURATION_SET:
                request["ConfigurationSetName"] = settings.LEDGERAX_SES_CONFIGURATION_SET
            if isinstance(message, TrackedMessage) and message.tags:
                request["EmailTags"] = [
                    {"Name": name, "Value": value} for name, value in message.tags.items()
                ]
            answer = client().send_email(**request)
            if isinstance(message, TrackedMessage):
                message.provider_id = answer["MessageId"]
        return len(email_messages)
