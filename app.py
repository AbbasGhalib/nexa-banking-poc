"""Nexa — NexaBank's AI banking assistant (Streamlit POC).

Run with:  streamlit run app.py
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Dict, List

import streamlit as st

import claude_client
from document_processor import process_document
from utils import (
    SYSTEM_PROMPT,
    normalize_extraction,
    parse_json_response,
    split_state_block,
)

st.set_page_config(
    page_title="NexaBank Assistant",
    page_icon="🏦",
    layout="centered",
)

LOGO_PATH = Path(__file__).parent / "assets" / "nexabank_logo.svg"

GREETING = (
    "Hi! I'm NexaBank's AI assistant. 👋 How can I help you today?\n\n"
    "I can help with a range of things — and I'm especially good at helping you "
    "open a new account. What brings you in today?"
)


# --------------------------------------------------------------------------- #
# Session state
# --------------------------------------------------------------------------- #
def init_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = [
            {"role": "assistant", "content": GREETING}
        ]
    if "conversation_history" not in st.session_state:
        st.session_state.conversation_history = []
    if "documents_received" not in st.session_state:
        st.session_state.documents_received = []
    # Tracked silently in the background (not shown in the simplified UI) so the
    # model stays consistent across turns.
    if "required_docs" not in st.session_state:
        st.session_state.required_docs = []
    if "customer_profile" not in st.session_state:
        st.session_state.customer_profile = {
            "type": "",
            "nationality": "",
            "account_type": "",
            "name": "",
        }
    if "session_stage" not in st.session_state:
        st.session_state.session_stage = "greeting"
    # Bumped after each send to reset the file_uploader widget.
    if "uploader_key" not in st.session_state:
        st.session_state.uploader_key = 0
    # Input-locking / loader control.
    if "processing" not in st.session_state:
        st.session_state.processing = False
    if "pending_uploads" not in st.session_state:
        st.session_state.pending_uploads = []
    if "pending_text" not in st.session_state:
        st.session_state.pending_text = None


def apply_state_block(state: Dict[str, Any] | None) -> None:
    """Merge a parsed <NEXA_STATE> block into session state (silent)."""
    if not state:
        return

    required = state.get("required_docs")
    if isinstance(required, list) and required:
        st.session_state.required_docs = [str(d) for d in required]

    profile = state.get("customer_profile")
    if isinstance(profile, dict):
        for key in ("type", "nationality", "account_type", "name"):
            value = profile.get(key)
            if value:
                st.session_state.customer_profile[key] = str(value)

    stage = state.get("session_stage")
    if isinstance(stage, str) and stage:
        st.session_state.session_stage = stage


# --------------------------------------------------------------------------- #
# Claude interaction
# --------------------------------------------------------------------------- #
def _record_turn(to_send: str, raw_reply: str) -> str:
    """Store a completed turn and return the visible (state-stripped) reply."""
    visible, state = split_state_block(raw_reply)
    apply_state_block(state)

    st.session_state.conversation_history.append(
        {"role": "user", "content": to_send}
    )
    st.session_state.conversation_history.append(
        {"role": "assistant", "content": raw_reply}
    )
    return visible


def handle_text(text: str) -> None:
    """Send a plain text message to Claude and append the reply."""
    try:
        raw_reply = claude_client.chat(
            st.session_state.conversation_history,
            text,
            SYSTEM_PROMPT,
        )
    except Exception as exc:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": f"⚠️ I ran into a problem reaching the assistant service: {exc}",
            }
        )
        return

    visible = _record_turn(text, raw_reply)
    st.session_state.messages.append({"role": "assistant", "content": visible})


def _process_one(file: Any) -> Dict[str, Any] | None:
    """Process + extract a single document, record it, return the extraction.

    Returns None if the document could not be processed at all (a user-facing
    error message is appended in that case).
    """
    filename = getattr(file, "name", "document")

    try:
        processed = process_document(file)
    except Exception as exc:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": (
                    f"⚠️ I couldn't process **{filename}**: {exc}\n\n"
                    "If this is a scanned PDF, please make sure it's a clear copy."
                ),
            }
        )
        return None

    try:
        raw_extraction = claude_client.extract_document(processed)
    except Exception as exc:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": f"⚠️ Extraction failed for **{filename}**: {exc}",
            }
        )
        return None

    parsed = parse_json_response(raw_extraction)
    if parsed is None:
        extraction_result = normalize_extraction(
            {
                "document_type": "Unrecognized Document",
                "identified_language": "Unknown",
                "extracted_fields": {},
                "confidence": "low",
                "issues": ["Could not parse a structured response from the document."],
            }
        )
    else:
        extraction_result = normalize_extraction(parsed)

    st.session_state.documents_received.append(
        {
            "filename": filename,
            "document_type": extraction_result["document_type"],
            "extracted_fields": extraction_result["extracted_fields"],
        }
    )
    extraction_result["_filename"] = filename
    return extraction_result


def handle_uploads(files: List[Any]) -> None:
    """Process one or more documents, then get a single combined reply."""
    extractions: List[Dict[str, Any]] = []
    for file in files:
        result = _process_one(file)
        if result is not None:
            extractions.append(result)

    if not extractions:
        return

    # Build one combined message containing every extraction.
    blocks = []
    for item in extractions:
        filename = item.pop("_filename", "document")
        blocks.append(
            f"--- Document: {filename} ---\n"
            + json.dumps(item, ensure_ascii=False, indent=2)
        )
    extraction_json = "\n\n".join(blocks)

    count = len(extractions)
    noun = "document" if count == 1 else "documents"
    agent_message = (
        f"The customer has uploaded {count} {noun}. Extraction results for each "
        f"are below:\n\n{extraction_json}\n\n"
        "First, run the TIER 1 immediate checks (CR active status, passport/CPR "
        "expiry, and low-confidence or unclear fields) on EACH document right now "
        "and flag any problem in this reply — do not wait for other documents. "
        "Then run any TIER 2 cross-document checks that are now possible with the "
        "documents received so far. Acknowledge everything received in a SINGLE "
        "combined reply, report validation outcomes clearly, and tell the customer "
        "what to provide next."
    )

    try:
        raw_reply = claude_client.chat(
            st.session_state.conversation_history,
            agent_message,
            SYSTEM_PROMPT,
        )
    except Exception as exc:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": f"⚠️ I couldn't continue the conversation: {exc}",
            }
        )
        return

    visible = _record_turn(agent_message, raw_reply)
    st.session_state.messages.append({"role": "assistant", "content": visible})


def run_pending() -> None:
    """Execute whatever work was queued before the loader was shown."""
    if st.session_state.pending_uploads:
        files = st.session_state.pending_uploads
        st.session_state.pending_uploads = []
        handle_uploads(files)
    elif st.session_state.pending_text is not None:
        text = st.session_state.pending_text
        st.session_state.pending_text = None
        handle_text(text)


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def render_logo() -> None:
    """Render the centered NexaBank logo at the top of the page."""
    try:
        svg = LOGO_PATH.read_text(encoding="utf-8")
        encoded = base64.b64encode(svg.encode("utf-8")).decode("utf-8")
        st.markdown(
            f"""
            <div style="text-align:center; padding: 8px 0 4px 0;">
                <img src="data:image/svg+xml;base64,{encoded}" width="240" alt="NexaBank"/>
            </div>
            """,
            unsafe_allow_html=True,
        )
    except Exception:
        st.markdown(
            "<h2 style='text-align:center;'>🏦 NexaBank</h2>",
            unsafe_allow_html=True,
        )


def render_chat() -> None:
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    init_state()
    render_logo()
    render_chat()

    busy = st.session_state.processing

    # Inputs are disabled while a document/message is being processed so the
    # customer can't queue conflicting actions mid-read. Files are only staged
    # here — nothing is read until the customer presses "Send".
    uploaded = st.file_uploader(
        "Attach document(s)",
        type=["pdf", "jpg", "jpeg", "png"],
        accept_multiple_files=True,
        key=f"doc_uploader_{st.session_state.uploader_key}",
        label_visibility="collapsed",
        disabled=busy,
    )

    # Staged-files preview + an explicit Send button so the customer can add as
    # many documents as they like before reading begins.
    send_clicked = False
    if uploaded and not busy:
        count = len(uploaded)
        noun = "document" if count == 1 else "documents"
        names = ", ".join(f"`{f.name}`" for f in uploaded)
        st.caption(f"📎 {count} {noun} ready to send: {names}")
        send_clicked = st.button(
            f"Send {noun}",
            type="primary",
            use_container_width=True,
        )

    prompt = st.chat_input(
        "Nexa is reading… please wait" if busy else "Type your message…",
        disabled=busy,
    )

    if busy:
        # Execution phase: show a live loader, do the queued work, then unlock.
        loader_text = (
            "Reading your document(s) — one moment…"
            if st.session_state.pending_uploads
            else "Thinking…"
        )
        with st.chat_message("assistant"):
            with st.spinner(loader_text):
                run_pending()
        st.session_state.processing = False
        st.rerun()
        return

    # Trigger phase: queue work, lock the UI, and rerun to show the loader.
    if send_clicked and uploaded:
        names = ", ".join(f"**{f.name}**" for f in uploaded)
        st.session_state.messages.append(
            {"role": "user", "content": f"📎 Uploaded: {names}"}
        )
        st.session_state.pending_uploads = list(uploaded)
        st.session_state.processing = True
        # Reset the uploader so the staged files clear after sending.
        st.session_state.uploader_key += 1
        st.rerun()

    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        st.session_state.pending_text = prompt
        st.session_state.processing = True
        st.rerun()


if __name__ == "__main__":
    main()
