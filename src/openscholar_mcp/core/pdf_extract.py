"""MIT/BSD-licensed PDF text extraction using pypdf (avoids AGPL PyMuPDF)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def _clean_page_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = _SPACE_RE.sub(" ", text)
    lines = [line.strip() for line in text.split("\n")]
    joined = "\n".join(lines)
    return _MULTI_NL_RE.sub("\n\n", joined).strip()


def extract_pdf_text(
    pdf_path: Path,
    max_pages: int = 12,
    max_chars: int = 18000,
) -> dict[str, Any]:
    """Extract cleaned text excerpts from a local PDF via pypdf."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "PDF extraction requires optional ppt dependencies. "
            "Install with: uv sync --extra ppt (or uv pip install 'pypdf>=5.0.0')"
        ) from exc

    reader = PdfReader(str(pdf_path))
    total_pages = len(reader.pages)
    limit = min(total_pages, max(1, max_pages))

    chunks: list[str] = []
    consumed = 0
    pages_extracted = 0
    truncated = False

    for idx in range(limit):
        raw_text = reader.pages[idx].extract_text() or ""
        cleaned = _clean_page_text(raw_text)
        if not cleaned:
            continue
        section = f"### Page {idx + 1}\n{cleaned}"
        if consumed + len(section) > max_chars:
            remaining = max(0, max_chars - consumed)
            if remaining > 80:
                chunks.append(section[:remaining].rstrip() + "\n[...truncated...]")
                pages_extracted += 1
            truncated = True
            break
        chunks.append(section)
        consumed += len(section) + 2
        pages_extracted += 1

    if total_pages > limit:
        truncated = True

    return {
        "pdf_path": str(pdf_path),
        "total_pages": total_pages,
        "pages_extracted": pages_extracted,
        "truncated": truncated,
        "char_count": sum(len(c) for c in chunks),
        "text": "\n\n".join(chunks),
    }


async def download_and_extract_oa_pdf(
    client: httpx.AsyncClient,
    pdf_url: str,
    dest_path: Path,
    max_pages: int = 12,
    max_chars: int = 18000,
) -> dict[str, Any]:
    """Download a legal open-access PDF (verifying PDF header) and extract text."""
    headers = {
        "Accept": "application/pdf,application/octet-stream;q=0.9,*/*;q=0.8",
    }
    resp = await client.get(pdf_url, headers=headers, follow_redirects=True, timeout=30.0)
    resp.raise_for_status()
    content = resp.content
    content_type = (resp.headers.get("content-type") or "").lower()
    if not content.startswith(b"%PDF") and "pdf" not in content_type:
        raise ValueError(
            f"URL did not return a PDF (content-type='{content_type or 'unknown'}')"
        )
    if not content.startswith(b"%PDF"):
        raise ValueError("Response content does not start with a valid %PDF header")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(content)
    extracted = extract_pdf_text(dest_path, max_pages=max_pages, max_chars=max_chars)
    extracted["source_url"] = pdf_url
    extracted["file_size_bytes"] = len(content)
    return extracted
