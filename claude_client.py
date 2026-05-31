"""Claude API wrapper for the Nexa banking assistant.

Exposes two entry points:

* ``extract_document(processed_doc)`` — runs a focused extraction prompt over a
  processed document (text or vision) and returns a structured JSON string.
* ``chat(conversation_history, new_user_message, system_prompt)`` — sends the
  full conversation history plus a new user message and returns the assistant's
  reply as a string.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Union

import anthropic
from dotenv import load_dotenv

load_dotenv()

MODEL = "claude-sonnet-4-6"
CHAT_MAX_TOKENS = 1500
EXTRACTION_MAX_TOKENS = 2000

EXTRACTION_PROMPT = """You are a document extraction specialist. Analyze this document carefully.

Return ONLY a valid JSON object with this exact structure:
{
  "document_type": "the type of document (e.g. Commercial Registration Certificate, CPR/National ID, Passport, Memorandum of Association, Board Resolution, Bank Statement, Tenancy Contract, Salary Certificate, etc.)",
  "identified_language": "primary language of the document",
  "extracted_fields": {
    "include every meaningful field you can read from the document"
  },
  "confidence": "high if all fields clearly readable, medium if some fields unclear, low if document is blurry or partially readable",
  "issues": ["list any fields that were unclear, missing, or potentially misread. Empty array if none."]
}

Do not include any text outside the JSON. Do not explain. Just return the JSON."""


_client: Optional[anthropic.Anthropic] = None


def _get_client() -> anthropic.Anthropic:
    """Lazily construct and cache the Anthropic client."""
    global _client
    if _client is None:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Add it to your .env file."
            )
        _client = anthropic.Anthropic(api_key=api_key)
    return _client


def _build_extraction_content(processed_doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build the user-message content blocks for an extraction request."""
    content: List[Dict[str, Any]] = []

    if processed_doc.get("mode") == "text":
        document_text = processed_doc.get("content", "")
        content.append(
            {
                "type": "text",
                "text": (
                    f"{EXTRACTION_PROMPT}\n\n"
                    f"--- DOCUMENT TEXT (filename: {processed_doc.get('filename')}) ---\n"
                    f"{document_text}"
                ),
            }
        )
        return content

    # Vision mode: one or more base64 images.
    images: List[str] = processed_doc.get("content", []) or []
    media_types: List[str] = processed_doc.get("media_types") or [
        "image/png"
    ] * len(images)

    content.append({"type": "text", "text": EXTRACTION_PROMPT})
    for image_b64, media_type in zip(images, media_types):
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": image_b64,
                },
            }
        )
    return content


def extract_document(processed_doc: Dict[str, Any]) -> str:
    """Send a processed document to Claude and return a structured JSON string.

    Args:
        processed_doc: Output of ``document_processor.process_document``.

    Returns:
        The model's response text, expected to be a JSON object string.
    """
    client = _get_client()
    content = _build_extraction_content(processed_doc)

    response = client.messages.create(
        model=MODEL,
        max_tokens=EXTRACTION_MAX_TOKENS,
        messages=[{"role": "user", "content": content}],
    )

    return _response_text(response)


def chat(
    conversation_history: List[Dict[str, Any]],
    new_user_message: Union[str, List[Dict[str, Any]]],
    system_prompt: str,
) -> str:
    """Send conversation history + a new user message and return the reply.

    Args:
        conversation_history: Prior turns as ``{"role", "content"}`` dicts.
        new_user_message: The new user message (plain string or content blocks).
        system_prompt: The Nexa system prompt.

    Returns:
        The assistant's reply text.
    """
    client = _get_client()

    messages: List[Dict[str, Any]] = list(conversation_history)
    messages.append({"role": "user", "content": new_user_message})

    response = client.messages.create(
        model=MODEL,
        max_tokens=CHAT_MAX_TOKENS,
        system=system_prompt,
        messages=messages,
    )

    return _response_text(response)


def _response_text(response: Any) -> str:
    """Concatenate all text blocks from a Claude message response."""
    parts: List[str] = []
    for block in response.content:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return "".join(parts).strip()
