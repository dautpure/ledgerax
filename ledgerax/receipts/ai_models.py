"""The Claude models a platform admin can pick to read an account's receipts.

Every model here has an ``eu.`` profile on Amazon Bedrock, so receipts stay in
the EU, and is allowed in the task role (``RECEIPT_AI_MODELS`` in
``infra/ledgerax_infra/config.py``; a test keeps the two lists equal). Adding a
model means adding it in both places. See ``docs/operations/receipt-reading.md``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AiModel:
    """A model that can read receipts.

    Attributes:
        code: What is stored on the account.
        name: Name shown to the platform admin.
        model: Bedrock model id, without region prefix.
        note: What sets it apart, for the platform admin.
    """

    code: str
    name: str
    model: str
    note: str

    @property
    def profile(self) -> str:
        """The Bedrock inference profile that keeps the receipt in the EU."""
        return f"eu.{self.model}"


#: The model used unless the platform admin picks another one.
DEFAULT = AiModel(
    "haiku-4-5", "Claude Haiku 4.5", "anthropic.claude-haiku-4-5-20251001-v1:0", "standard"
)
MODELS: tuple[AiModel, ...] = (
    DEFAULT,
    AiModel(
        "haiku-5-5",
        "Claude Haiku 5.5",
        "anthropic.claude-haiku-5-5",
        "cheapest; first check that AWS allows it",
    ),
    AiModel(
        "sonnet-5-5",
        "Claude Sonnet 5.5",
        "anthropic.claude-sonnet-5-5",
        "about twice the price; first check that AWS allows it",
    ),
)
BY_CODE = {m.code: m for m in MODELS}


def choices() -> list[tuple[str, str]]:
    """Choices for :attr:`ledgerax.tenancy.models.Account.receipt_ai_model`.

    Returns:
        ``(code, label)`` pairs; the empty code means off.
    """
    return [("", "Off"), *((m.code, f"On: {m.name} ({m.note})") for m in MODELS)]
