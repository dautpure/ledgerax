"""E-mail backend that can redirect every message to one address.

Staging must never mail real customers. With ``LEDGERAX_EMAIL_REDIRECT_TO``
set, :class:`RedirectingEmailBackend` replaces the recipients of every
message with that address and names the original recipients in the subject
and in an ``X-Ledgerax-Original-To`` header. The real sending is done by the
backend named in ``LEDGERAX_EMAIL_BACKEND`` (console output until Amazon SES
is configured). Mail to the customers of our users goes through
:class:`CustomerEmailBackend`, which sends with ``LEDGERAX_CUSTOMER_EMAIL_BACKEND``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.mail.backends.base import BaseEmailBackend
from django.utils.module_loading import import_string


def redirect_message(message: EmailMessage, to: str) -> EmailMessage:
    """Send a message to ``to`` instead of its own recipients.

    Args:
        message: The message to change in place.
        to: The address that receives everything.

    Returns:
        The same message, readdressed.
    """
    original = [*message.to, *message.cc, *message.bcc]
    message.subject = f"[to {', '.join(original)}] {message.subject}"
    message.extra_headers = {
        **message.extra_headers,
        "X-Ledgerax-Original-To": ", ".join(original),
    }
    message.to, message.cc, message.bcc = [to], [], []
    return message


class RedirectingEmailBackend(BaseEmailBackend):
    """Pass messages to the real backend, readdressed when a redirect is set.

    Attributes:
        setting: Name of the setting that holds the real backend.
    """

    setting = "LEDGERAX_EMAIL_BACKEND"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.inner = import_string(getattr(settings, self.setting))()

    def send_messages(self, email_messages: Sequence[EmailMessage]) -> int:
        """Send the messages, to the redirect address if one is configured.

        Args:
            email_messages: Messages to send.

        Returns:
            The number of messages sent.
        """
        to = settings.LEDGERAX_EMAIL_REDIRECT_TO
        if to:
            email_messages = [redirect_message(m, to) for m in email_messages]
        return self.inner.send_messages(email_messages) or 0


class CustomerEmailBackend(RedirectingEmailBackend):
    """The same for invoices, quotes and reminders to our users' customers."""

    setting = "LEDGERAX_CUSTOMER_EMAIL_BACKEND"
