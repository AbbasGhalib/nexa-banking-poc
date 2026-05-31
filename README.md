# Nexa — NexaBank AI Banking Assistant (POC)

Nexa is a Streamlit proof-of-concept chatbot that guides customers through
opening a NexaBank account. It is warm, multilingual (English by default,
Arabic when the customer writes in Arabic), and reads uploaded documents using
Claude — extracting structured data and running cross-document validation.

## Features

- **Guided account opening** for Personal, Corporate/SME, and Sole
  Proprietorship customers (plus clubs/societies and foreign branches).
- **Document intelligence**
  - PDFs: text extraction via `pdfplumber`; automatic vision fallback (first 3
    pages) for scanned PDFs via `pdf2image`.
  - Images (JPG/PNG): always processed with Claude vision.
  - Documents are identified by their **visual content**, never by filename.
- **Inline extraction cards** showing document type, language, confidence, and a
  clean field/value table for every uploaded document.
- **Cross-document validation**: signatory consistency, CR ↔ MOA company-name
  match, CR active status, document expiry, and UBO coverage.
- **Live sidebar** with a document checklist (✅ / ⏳) and session info
  (customer type, nationality, account type, name, stage).

## Project structure

```
nexa-banking-poc/
├── app.py                  # Main Streamlit app (UI, session state, flow)
├── document_processor.py   # PDF/image extraction (text-first, vision fallback)
├── claude_client.py        # Claude API wrapper (extraction + chat)
├── utils.py                # System prompt, JSON parsing, helpers
├── requirements.txt
├── .env                    # ANTHROPIC_API_KEY (not committed)
└── README.md
```

## Requirements

- Python 3.11+
- An Anthropic API key (model: `claude-sonnet-4-20250514`)
- **poppler** — system dependency for `pdf2image` (scanned-PDF vision fallback)

### Installing poppler

- **Ubuntu/Debian:** `sudo apt-get install poppler-utils`
- **macOS:** `brew install poppler`
- **Windows:** download the latest binary from
  [poppler-windows](https://github.com/oschwartz10612/poppler-windows/releases),
  extract it, and add its `bin/` folder to your `PATH`.

## Setup

```bash
# 1. (Recommended) create a virtual environment
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Add your Anthropic API key to .env
#    ANTHROPIC_API_KEY=sk-ant-...
```

## Running

```bash
streamlit run app.py
```

Then open the local URL Streamlit prints (usually http://localhost:8501).

## How it works

1. The customer chats with Nexa to identify their account type.
2. Nexa presents the required documents and the customer uploads them one at a
   time (PDF/JPG/PNG).
3. Each upload is processed (`document_processor`) and sent to Claude for
   structured extraction (`claude_client.extract_document`).
4. The extraction JSON is shown as an inline card and fed back into the
   conversation so Nexa can acknowledge the document, update the checklist, and
   run cross-document validation.
5. When enough documents pass validation, Nexa confirms account opening and
   issues a reference number.

## Notes

- This is a **proof of concept**. No data is persisted; everything lives in
  Streamlit session state for the duration of the browser session.
- Validation and extraction are performed by the model based on the actual
  document content — results should be treated as assistive, not authoritative.
- Keep your `.env` private; never commit real API keys.
