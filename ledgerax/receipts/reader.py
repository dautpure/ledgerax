"""Read a receipt file: e-invoice first (exact, free), then AI.

The AI reader sends the photo or PDF to Claude on Amazon Bedrock, in the
app's own AWS account and region, and asks for the details as JSON that
follows a fixed schema. The caller says which model reads it, because that is
set per account (:mod:`ledgerax.receipts.ai_access`). Nothing is booked from
what it returns: people check it on the review screen first. Which reader runs
is set with ``LEDGERAX_RECEIPT_AI`` (``off`` or ``bedrock``).
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any, Protocol

from django.conf import settings

from ledgerax.receipts import ubl
from ledgerax.receipts.ai_models import DEFAULT, AiModel
from ledgerax.receipts.extraction import Extraction, ReadLine, to_date, to_decimal

logger = logging.getLogger(__name__)

#: Image types Claude reads directly.
IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
#: Longest side of a photo sent to the AI; bigger photos are scaled down
#: (smaller requests, and receipts stay readable well below this).
MAX_SIDE = 2000
#: Largest PDF sent to the AI.
MAX_PDF = 20 * 1024 * 1024

#: The answer must follow this JSON schema (structured output). The fields come
#: in this order: the AI first says what it sees, then picks the kind. Don't ask
#: "is this a receipt?": Haiku 4.5 then said no to plain invoices.
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "seen",
        "document_kind",
        "supplier_name",
        "supplier_vat",
        "supplier_kvk",
        "supplier_iban",
        "number",
        "date",
        "due_date",
        "currency",
        "total",
        "card_last4",
        "lines",
        "confidence",
    ],
    "properties": {
        "seen": {"type": "string"},
        "document_kind": {
            "type": "string",
            "enum": ["receipt", "invoice", "credit_note", "payment_reminder", "quote", "other"],
        },
        "supplier_name": {"type": "string"},
        "supplier_vat": {"type": "string"},
        "supplier_kvk": {"type": "string"},
        "supplier_iban": {"type": "string"},
        "number": {"type": "string"},
        "date": {"type": "string"},
        "due_date": {"type": "string"},
        "currency": {"type": "string"},
        "total": {"type": "string"},
        "card_last4": {"type": "string"},
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["description", "vat_rate", "net", "vat"],
                "properties": {
                    "description": {"type": "string"},
                    "vat_rate": {"type": "string"},
                    "net": {"type": "string"},
                    "vat": {"type": "string"},
                },
            },
        },
        "confidence": {
            "type": "object",
            "additionalProperties": False,
            "required": ["supplier", "date", "number", "total", "lines"],
            "properties": {
                "supplier": {"type": "number"},
                "date": {"type": "number"},
                "number": {"type": "number"},
                "total": {"type": "number"},
                "lines": {"type": "number"},
            },
        },
    },
}

#: Shown with documents that need another treatment than a receipt or invoice.
KIND_NOTES = {
    "credit_note": "This is a credit note: the supplier gives money back, so the amounts are "
    "negative. Book it as a bill.",
    "payment_reminder": "This looks like a payment reminder. Check that the invoice itself is "
    "in your books, and don't book the reminder as well.",
    "quote": "This looks like a quote, order or pro forma, not an invoice. Wait for the invoice "
    "before you book it.",
}
#: Shown with a document the AI doesn't take for any of these.
DOUBT = "The AI doubts that this is a receipt or invoice. Check it before you book it."
#: The same, when it read no details either.
NOTHING_READ = "This does not look like a receipt or invoice, and no details could be read."
#: Shown when the kind is clear, but nothing on it is.
UNREADABLE = "No details could be read; type them in."

PROMPT = """You read receipts and supplier invoices for a Dutch bookkeeping app.
Return the details of the attached document as JSON.

- seen: one short English sentence that says what kind of document this is.
  If no document reached you or the page is empty, say that.
- document_kind, one of:
  "receipt": paid on the spot (till receipt, card slip, "kassabon");
  "invoice": a supplier's invoice ("factuur"), paid or still to pay, also when
  it is marked as a test, sample or copy;
  "credit_note": the supplier gives money back ("creditnota", "creditfactuur");
  "payment_reminder": asks to pay an earlier invoice ("herinnering", "aanmaning");
  "quote": a quote, order confirmation or pro forma ("offerte", "orderbevestiging");
  "other": anything else, such as a bank statement or a photo of something else.
  Fill in the other fields whatever the kind is.
- Dates as YYYY-MM-DD. Amounts as plain numbers with a dot, e.g. 12.50.
- lines: one line per VAT rate as printed in the VAT summary (BTW 21%, 9%,
  0%), with the amount excluding VAT (net) and the VAT. If the document
  shows no VAT summary, give one line with the total as net, "0" as VAT and
  an empty vat_rate. Use a short description of what was bought.
- supplier_vat: the VAT number (e.g. NL123456789B01), supplier_kvk: the
  8-digit KvK number, card_last4: the last 4 digits of the card if printed.
- Use an empty string for anything you cannot read. Never guess numbers:
  give an empty string and a low confidence instead.
- confidence: 0 to 1 per field, how sure you are that you read it right."""


class ReadError(Exception):
    """The file could not be read by the AI (refused, unreadable, service down)."""


class AiClient(Protocol):
    """What the reader needs from an Anthropic client (to swap in tests)."""

    messages: Any


def _client() -> AiClient:
    """Create the Bedrock client (credentials come from the task role).

    Returns:
        An Anthropic client for Bedrock.
    """
    # Not AnthropicBedrockMantle: that endpoint doesn't serve the model in
    # Frankfurt. See docs/operations/receipt-reading.md.
    from anthropic import AnthropicBedrock

    return AnthropicBedrock(  # type: ignore[no-any-return]
        aws_region=settings.LEDGERAX_RECEIPT_AI_REGION, timeout=120.0, max_retries=2
    )


def model_options(model: str) -> dict[str, Any]:
    """Request settings that differ per Claude model.

    Models before Claude 4.7 only take Bedrock's older API version, and Haiku
    4.5 has no effort setting. So the platform admin can
    pick another model without a code change.

    Args:
        model: Bedrock model or inference profile id.

    Returns:
        Arguments for ``messages.create``, with the JSON answer format.
    """
    answer_format = {"type": "json_schema", "schema": SCHEMA}
    version = re.search(r"claude-[a-z]+-(\d+)(?:-(\d{1,2})(?!\d))?", model)
    if version and (int(version[1]), int(version[2] or 0)) < (4, 7):
        return {
            "output_config": {"format": answer_format},
            "extra_body": {"anthropic_version": "bedrock-2023-05-31"},
        }
    return {"output_config": {"effort": "medium", "format": answer_format}}


def _image_block(data: bytes, suffix: str) -> dict[str, Any]:
    """An image content block, scaled down if the photo is large.

    Args:
        data: Image bytes.
        suffix: File extension.

    Returns:
        The content block.
    """
    media_type = IMAGE_TYPES[suffix]
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as original:
            if max(original.size) > MAX_SIDE or len(data) > 3 * 1024 * 1024:
                img = ImageOps.exif_transpose(original).convert("RGB")
                img.thumbnail((MAX_SIDE, MAX_SIDE))
                out = io.BytesIO()
                img.save(out, "JPEG", quality=85)
                data, media_type = out.getvalue(), "image/jpeg"
    except (OSError, ValueError):
        pass  # Send it as it is; the AI says if it can't read it.
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.b64encode(data).decode(),
        },
    }


def ai_supports(name: str) -> bool:
    """Whether the AI can read this kind of file.

    Args:
        name: File name.

    Returns:
        True for photos (JPG, PNG, GIF, WebP) and PDFs.
    """
    suffix = PurePosixPath(name.lower()).suffix
    return suffix in IMAGE_TYPES or suffix == ".pdf"


def _parse(answer: dict[str, Any]) -> Extraction:
    """Turn the AI's JSON answer into an :class:`Extraction`.

    Args:
        answer: The JSON object.

    Returns:
        What was read. The details are always kept; ``note`` holds a warning
        when it is not a normal receipt or invoice. A credit note gets negative
        amounts, as in an e-invoice.
    """
    lines = []
    for raw in answer.get("lines") or []:
        net = to_decimal(raw.get("net"))
        if net is None:
            continue
        lines.append(
            ReadLine(
                description=str(raw.get("description") or "")[:300],
                vat_rate=to_decimal(raw.get("vat_rate")),
                net=net,
                vat=to_decimal(raw.get("vat")) or Decimal("0.00"),
            )
        )
    kind = answer.get("document_kind")
    total = to_decimal(answer.get("total"))
    if kind == "credit_note":
        printed = total if total is not None else sum((ln.net for ln in lines), Decimal("0.00"))
        if printed > 0:
            total = -total if total is not None else None
            for line in lines:
                line.net, line.vat = -line.net, -line.vat
    conf = {}
    for key, value in (answer.get("confidence") or {}).items():
        try:
            conf[key] = max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            conf[key] = 0.0
    kvk = "".join(ch for ch in str(answer.get("supplier_kvk") or "") if ch.isdigit())
    found = Extraction(
        method="ai",
        document_type="receipt" if kind in ("receipt", None) else "invoice",
        supplier_name=str(answer.get("supplier_name") or "")[:200],
        supplier_vat=str(answer.get("supplier_vat") or "").replace(" ", "").upper()[:20],
        supplier_kvk=kvk if len(kvk) == 8 else "",
        supplier_iban=str(answer.get("supplier_iban") or "").replace(" ", "").upper()[:34],
        number=str(answer.get("number") or "")[:60],
        date=to_date(answer.get("date")),
        due_date=to_date(answer.get("due_date")),
        currency=(str(answer.get("currency") or "EUR").upper() or "EUR")[:3],
        total=total,
        card_last4=str(answer.get("card_last4") or "")[-4:],
        lines=lines,
        confidence=conf,
    )
    anything = found.supplier_name or found.number or found.date or found.total or lines
    if kind == "other":
        found.note = DOUBT if anything else NOTHING_READ
    elif not anything:
        found.note = UNREADABLE
    else:
        found.note = KIND_NOTES.get(str(kind), "")
    seen = " ".join(str(answer.get("seen") or "").split())[:150]
    if seen and (kind == "other" or not anything):
        found.note += f' The AI describes the file as: "{seen}"'
    return found


def _log_answer(response: Any, size: int, answer: dict[str, Any] | None = None) -> None:
    """Log how the AI answered, without anything that is on the receipt.

    The input tokens show whether the file reached the model: a PDF page adds
    well over a thousand to the instructions.

    Args:
        response: The AI's response.
        size: Bytes in the file that was sent.
        answer: The parsed answer, if it could be used.
    """
    usage = getattr(response, "usage", None)
    logger.info(
        "Receipt AI answered: model=%s stop=%s input_tokens=%s output_tokens=%s file_bytes=%s "
        "kind=%s filled=%s",
        getattr(response, "model", None),
        response.stop_reason,
        getattr(usage, "input_tokens", None),
        getattr(usage, "output_tokens", None),
        size,
        None if answer is None else answer.get("document_kind"),
        None if answer is None else sorted(k for k in SCHEMA["properties"] if answer.get(k)),
    )


def read_with_ai(
    data: bytes, name: str, client: AiClient | None = None, *, model: AiModel = DEFAULT
) -> Extraction:
    """Ask Claude to read a photo or PDF.

    Args:
        data: File bytes.
        name: File name.
        client: Anthropic client; Bedrock by default.
        model: The model that reads it.

    Returns:
        What was read.

    Raises:
        ReadError: If the file type isn't supported, the AI refused or
            didn't answer with valid JSON, or the service failed.
    """
    suffix = PurePosixPath(name.lower()).suffix
    if suffix == ".pdf":
        if len(data) > MAX_PDF:
            raise ReadError("This PDF is too large to read; type the details in.")
        block: dict[str, Any] = {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(data).decode(),
            },
        }
    elif suffix in IMAGE_TYPES:
        block = _image_block(data, suffix)
    else:
        raise ReadError("Only photos (JPG, PNG, WebP) and PDFs can be read; type the details in.")
    import anthropic

    client = client or _client()
    try:
        response = client.messages.create(
            model=model.profile,
            max_tokens=16000,  # Includes the model's thinking.
            messages=[{"role": "user", "content": [block, {"type": "text", "text": PROMPT}]}],
            **model_options(model.profile),
        )
    except (
        anthropic.BadRequestError,
        anthropic.AuthenticationError,
        anthropic.PermissionDeniedError,
        anthropic.NotFoundError,
    ) as exc:
        # Trying again won't help: the model, its access or the request is wrong.
        logger.error("Receipt AI is not set up right (%s): %s", exc.status_code, exc)
        raise ReadError(
            "AI reading is not available right now; type the details in. "
            "Ledgerax support has to look at this."
        ) from exc
    except anthropic.APIError as exc:
        logger.warning("Receipt AI call failed: %s", exc)
        raise ReadError("The reading service did not answer. Try Read again later.") from exc
    if response.stop_reason == "refusal":
        _log_answer(response, len(data))
        raise ReadError("The reading service declined this file; type the details in.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as exc:
        _log_answer(response, len(data))
        raise ReadError("The answer could not be understood; type the details in.") from exc
    if not isinstance(answer, dict):
        raise ReadError("The answer could not be understood; type the details in.")
    _log_answer(response, len(data), answer)
    return _parse(answer)


def read_file(
    data: bytes, name: str, *, model: AiModel | None, client: AiClient | None = None
) -> Extraction:
    """Read a receipt: as an e-invoice if it is one, else with AI if allowed.

    Args:
        data: File bytes.
        name: File name.
        model: The AI model to use, or None when the AI may not read it (off
            for the account, or no scans left).
        client: Anthropic client for tests.

    Returns:
        What was read.

    Raises:
        ReadError: When it isn't an e-invoice and the AI may not or could
            not read it.
    """
    found = ubl.read(data, name)
    if found is not None:
        return found
    if model is None:
        raise ReadError("Not read automatically; type the details in.")
    return read_with_ai(data, name, client, model=model)
