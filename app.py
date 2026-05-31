"""Nexa — NexaBank's AI banking assistant (Streamlit POC).

Run with:  streamlit run app.py
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import streamlit as st

import claude_client
from document_processor import process_document
from utils import (
    SYSTEM_PROMPT,
    confidence_badge,
    doc_received,
    fields_to_rows,
    normalize_extraction,
    parse_json_response,
    split_state_block,
)

st.set_page_config(
    page_title="Nexa — NexaBank Assistant",
    page_icon="🏦",
    layout="wide",
)

GREETING = (
    "Hello and welcome to **NexaBank**! 👋 I'm **Nexa**, your personal account "
    "opening assistant. I can help you open a personal, corporate, or sole "
    "proprietorship account. To get started, could you tell me a little about "
    "the type of account you'd like to open?"
)


# --------------------------------------------------------------------------- #
# Session state
# --------------------------------------------------------------------------- #
def init_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = [
            {"role": "assistant", "content": GREETING, "card_data": None}
        ]
    if "conversation_history" not in st.session_state:
        st.session_state.conversation_history = []
    if "documents_received" not in st.session_state:
        st.session_state.documents_received = []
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
    if "processed_upload_ids" not in st.session_state:
        st.session_state.processed_upload_ids = set()


def apply_state_block(state: Dict[str, Any] | None) -> None:
    """Merge a parsed <NEXA_STATE> block into session state."""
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
def run_agent_turn(user_message: str, history_entry: str | None = None) -> None:
    """Send a user message to Claude, store visible reply + update state.

    Args:
        user_message: Text appended to the Claude conversation history.
        history_entry: Optional alternate text to store in history (used when the
            visible chat message differs from what Claude should receive).
    """
    to_send = history_entry if history_entry is not None else user_message

    try:
        raw_reply = claude_client.chat(
            st.session_state.conversation_history,
            to_send,
            SYSTEM_PROMPT,
        )
    except Exception as exc:  # surface API/setup errors gracefully
        error_text = (
            f"⚠️ I ran into a problem reaching the assistant service: {exc}"
        )
        st.session_state.messages.append(
            {"role": "assistant", "content": error_text, "card_data": None}
        )
        return

    visible, state = split_state_block(raw_reply)
    apply_state_block(state)

    # Record both sides in the Claude history (store full raw reply so the model
    # keeps its own state context on later turns).
    st.session_state.conversation_history.append(
        {"role": "user", "content": to_send}
    )
    st.session_state.conversation_history.append(
        {"role": "assistant", "content": raw_reply}
    )

    st.session_state.messages.append(
        {"role": "assistant", "content": visible, "card_data": None}
    )


def handle_text_message(text: str) -> None:
    st.session_state.messages.append(
        {"role": "user", "content": text, "card_data": None}
    )
    run_agent_turn(text)


def handle_upload(file: Any) -> None:
    """Full upload pipeline: process → extract → record → agent turn."""
    filename = getattr(file, "name", "document")

    # 1-2. Show the upload as a user chat message.
    st.session_state.messages.append(
        {
            "role": "user",
            "content": f"📎 Uploaded: **{filename}**",
            "card_data": None,
        }
    )

    # 3. Process the document into text or vision form.
    try:
        processed = process_document(file)
    except Exception as exc:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": (
                    f"⚠️ I couldn't process **{filename}**: {exc}\n\n"
                    "If this is a scanned PDF, make sure poppler is installed."
                ),
                "card_data": None,
            }
        )
        return

    # 4. Extract structured data with Claude.
    try:
        raw_extraction = claude_client.extract_document(processed)
    except Exception as exc:
        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": f"⚠️ Extraction failed for **{filename}**: {exc}",
                "card_data": None,
            }
        )
        return

    # 5. Parse JSON response.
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

    # 6. Append to documents_received.
    st.session_state.documents_received.append(
        {
            "filename": filename,
            "document_type": extraction_result["document_type"],
            "extracted_fields": extraction_result["extracted_fields"],
        }
    )

    # 7-8. Build the message to Claude including extraction JSON.
    extraction_json = json.dumps(extraction_result, ensure_ascii=False, indent=2)
    agent_message = (
        "The customer has uploaded a document. Here are the extraction results:\n"
        f"{extraction_json}\n\n"
        "Continue the account opening conversation accordingly. Apply "
        "cross-document validation rules if you now have enough documents to do so."
    )

    # 9-10. Get agent reply and attach the extraction card to it.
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
                "card_data": extraction_result,
            }
        )
        return

    visible, state = split_state_block(raw_reply)
    apply_state_block(state)

    st.session_state.conversation_history.append(
        {"role": "user", "content": agent_message}
    )
    st.session_state.conversation_history.append(
        {"role": "assistant", "content": raw_reply}
    )

    st.session_state.messages.append(
        {"role": "assistant", "content": visible, "card_data": extraction_result}
    )


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def render_extraction_card(extraction: Dict[str, Any]) -> None:
    """Render an extraction result as a clean field/value card."""
    doc_type = extraction.get("document_type", "Document")
    language = extraction.get("identified_language", "Unknown")
    confidence = extraction.get("confidence", "unknown")
    issues = extraction.get("issues", [])
    rows = fields_to_rows(extraction.get("extracted_fields", {}))

    with st.container(border=True):
        st.markdown(f"### 📄 {doc_type}")
        meta_cols = st.columns(2)
        meta_cols[0].markdown(f"**Language:** {language}")
        meta_cols[1].markdown(f"**Confidence:** {confidence_badge(confidence)}")

        if rows:
            st.dataframe(
                rows,
                hide_index=True,
                use_container_width=True,
                column_config={
                    "Field": st.column_config.TextColumn("Field", width="medium"),
                    "Value": st.column_config.TextColumn("Value", width="large"),
                },
            )
        else:
            st.info("No structured fields could be extracted from this document.")

        if issues:
            issue_lines = "\n".join(f"- {issue}" for issue in issues)
            st.warning(f"**Issues / unclear fields:**\n{issue_lines}")


def render_chat() -> None:
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            if message.get("content"):
                st.markdown(message["content"])
            if message.get("card_data"):
                render_extraction_card(message["card_data"])


def render_sidebar() -> None:
    st.markdown("## 📋 Document Checklist")
    required = st.session_state.required_docs
    received = st.session_state.documents_received

    if not required:
        st.caption(
            "The required documents will appear here once we identify your "
            "account type."
        )
    else:
        for doc in required:
            done = doc_received(doc, received)
            icon = "✅" if done else "⏳"
            st.markdown(f"{icon} {doc}")

        done_count = sum(1 for d in required if doc_received(d, received))
        st.progress(
            done_count / len(required) if required else 0.0,
            text=f"{done_count} of {len(required)} required documents received",
        )

    if received:
        with st.expander(f"📥 Received documents ({len(received)})", expanded=False):
            for doc in received:
                st.markdown(f"- **{doc['document_type']}** — `{doc['filename']}`")

    st.divider()

    st.markdown("## 👤 Session Info")
    profile = st.session_state.customer_profile
    st.markdown(f"**Customer type:** {profile.get('type') or '—'}")
    st.markdown(f"**Nationality:** {profile.get('nationality') or '—'}")
    st.markdown(f"**Account type:** {profile.get('account_type') or '—'}")
    st.markdown(f"**Name:** {profile.get('name') or '—'}")

    stage = st.session_state.session_stage
    stage_labels = {
        "greeting": "👋 Greeting",
        "collecting": "📂 Collecting documents",
        "verifying": "🔍 Verifying",
        "complete": "🎉 Complete",
    }
    st.markdown(f"**Stage:** {stage_labels.get(stage, stage)}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    init_state()

    st.title("🏦 Nexa — NexaBank Account Opening Assistant")
    st.caption(
        "A warm, multilingual assistant that guides you through opening your "
        "NexaBank account."
    )

    col_chat, col_sidebar = st.columns([0.65, 0.35])

    with col_chat:
        render_chat()

        uploaded = st.file_uploader(
            "Upload a document (PDF, JPG, or PNG)",
            type=["pdf", "jpg", "jpeg", "png"],
            accept_multiple_files=False,
            key="doc_uploader",
        )

        prompt = st.chat_input("Type your message…")

    with col_sidebar:
        render_sidebar()

    # Handle a new upload (only once per file).
    if uploaded is not None:
        upload_id = f"{uploaded.name}-{uploaded.size}"
        if upload_id not in st.session_state.processed_upload_ids:
            st.session_state.processed_upload_ids.add(upload_id)
            with st.spinner(f"Reading {uploaded.name}…"):
                handle_upload(uploaded)
            st.rerun()

    # Handle a new text message.
    if prompt:
        handle_text_message(prompt)
        st.rerun()


if __name__ == "__main__":
    main()
