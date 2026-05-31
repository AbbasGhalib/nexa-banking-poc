"""Document processing for the Nexa banking assistant.

Handles two input categories:

1. PDFs
   - Priority 1: extract embedded text with pdfplumber. If the stripped text is
     longer than ``TEXT_MIN_CHARS`` we treat the PDF as a digital document and
     hand the plain text to Claude.
   - Priority 2 (scanned PDFs): render the first ``MAX_VISION_PAGES`` pages to
     images with pdf2image and return base64-encoded PNGs for Claude vision.

2. Images (JPG/PNG)
   - Always processed with vision. The raw bytes are base64-encoded and returned
     as a single image.

``process_document`` returns a normalized dict consumed by ``claude_client``::

    {
        "mode": "text" | "vision",
        "content": str | list[str],   # text, or list of base64 PNG/JPEG strings
        "filename": str,
        "file_type": "pdf" | "image",
        "media_types": list[str],     # present in vision mode, parallel to content
    }
"""

from __future__ import annotations

import base64
import io
from typing import Any, Dict, List

import pdfplumber
from pdf2image import convert_from_bytes
from PIL import Image

# A digital PDF should yield at least this many characters once stripped.
TEXT_MIN_CHARS = 150

# Cap the number of rendered pages for scanned PDFs to control vision cost.
MAX_VISION_PAGES = 3

# DPI used when rasterising scanned PDF pages.
PDF_RENDER_DPI = 200


def _read_bytes(file: Any) -> bytes:
    """Return the raw bytes of an uploaded file-like object."""
    # Streamlit's UploadedFile supports getvalue(); fall back to read().
    if hasattr(file, "getvalue"):
        data = file.getvalue()
    else:
        try:
            file.seek(0)
        except Exception:
            pass
        data = file.read()
    return data


def _get_filename(file: Any) -> str:
    return getattr(file, "name", "uploaded_document")


def _image_to_base64(image: Image.Image, fmt: str = "PNG") -> str:
    """Encode a PIL image as a base64 string."""
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _extract_pdf_text(data: bytes) -> str:
    """Extract all embedded text from a PDF using pdfplumber."""
    parts: List[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            if page_text:
                parts.append(page_text)
    return "\n".join(parts).strip()


def _pdf_to_base64_images(data: bytes) -> List[str]:
    """Render the first MAX_VISION_PAGES PDF pages to base64 PNG images."""
    pages = convert_from_bytes(
        data,
        dpi=PDF_RENDER_DPI,
        first_page=1,
        last_page=MAX_VISION_PAGES,
    )
    return [_image_to_base64(page, fmt="PNG") for page in pages]


def _process_pdf(data: bytes, filename: str) -> Dict[str, Any]:
    """Process a PDF: prefer embedded text, fall back to vision."""
    try:
        text = _extract_pdf_text(data)
    except Exception:
        text = ""

    if len(text) > TEXT_MIN_CHARS:
        return {
            "mode": "text",
            "content": text,
            "filename": filename,
            "file_type": "pdf",
        }

    # Scanned / image-only PDF: fall back to vision.
    images = _pdf_to_base64_images(data)
    return {
        "mode": "vision",
        "content": images,
        "filename": filename,
        "file_type": "pdf",
        "media_types": ["image/png"] * len(images),
    }


def _process_image(data: bytes, filename: str) -> Dict[str, Any]:
    """Process a JPG/PNG upload: always vision, single base64 image."""
    media_type = "image/png"
    lowered = filename.lower()
    if lowered.endswith((".jpg", ".jpeg")):
        media_type = "image/jpeg"

    encoded = base64.b64encode(data).decode("utf-8")
    return {
        "mode": "vision",
        "content": [encoded],
        "filename": filename,
        "file_type": "image",
        "media_types": [media_type],
    }


def process_document(file: Any) -> Dict[str, Any]:
    """Normalize an uploaded file into a Claude-ready document dict.

    Args:
        file: A Streamlit ``UploadedFile`` (or any object exposing ``name`` and
            ``getvalue``/``read``).

    Returns:
        A dict with keys ``mode``, ``content``, ``filename`` and ``file_type``
        (plus ``media_types`` in vision mode).
    """
    filename = _get_filename(file)
    data = _read_bytes(file)
    lowered = filename.lower()

    if lowered.endswith(".pdf"):
        return _process_pdf(data, filename)

    return _process_image(data, filename)
