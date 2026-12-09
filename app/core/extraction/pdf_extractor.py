"""
PDF text extraction.

Primary path: ``pypdf`` (pure-Python, no native dependencies).
Fallback path: a small content-stream scanner that understands the basic
``(string) Tj`` and ``[(string) ...] TJ`` text operators.  The fallback makes
the pipeline usable on machines where pypdf is unavailable and also recovers
text from very simple PDFs that pypdf cannot decode (e.g. missing fonts).

All work is bounded by ExtractionLimits.
"""
from __future__ import annotations
import re
import time
import zlib
from pathlib import Path

from app.core.extraction.base import ExtractionLimits, ExtractionResult, clean_text

_PDF_ESCAPES = {
    ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12,
    ord("("): 40, ord(")"): 41, ord("\\"): 92,
}

_STREAM_RE = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)
_TJ_ITEM_RE = re.compile(rb"\((?:\\.|[^\\()])*\)\s*Tj")
_TJ_ARRAY_RE = re.compile(rb"\[(.*?)\]\s*TJ", re.DOTALL)
_PAREN_RE = re.compile(rb"\((?:\\.|[^\\()])*\)")
_META_RE = re.compile(rb"/(Title|Author|Subject|Keywords|Creator)\s*\(((?:\\.|[^\\()])*)\)")


def extract(path: Path, limits: ExtractionLimits) -> ExtractionResult:
    text, metadata, truncated = _extract_with_pypdf(path, limits)
    if text.strip():
        return ExtractionResult(text=text, metadata=metadata, truncated=truncated)

    fallback = _extract_basic_streams(path, limits)
    if fallback.text.strip():
        for key, value in metadata.items():
            fallback.metadata.setdefault(key, value)
        return fallback

    # No text recovered — still return metadata (and any error from pypdf).
    return ExtractionResult(
        text=text,
        metadata=metadata,
        error=fallback.error,
        truncated=truncated or fallback.truncated,
    )


# ── pypdf path ────────────────────────────────────────────────────────────────

def _extract_with_pypdf(
    path: Path, limits: ExtractionLimits
) -> tuple[str, dict[str, str], bool]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:  # pragma: no cover - depends on environment
        return "", {}, False

    metadata: dict[str, str] = {}
    try:
        reader = PdfReader(str(path))
        info = reader.metadata
        if info:
            for key in ("Title", "Author", "Subject", "Keywords", "Creator"):
                value = info.get(f"/{key}")
                if value:
                    metadata[key.lower()] = clean_text(value)
        pages = reader.pages
    except Exception:
        return "", {}, False

    start = time.monotonic()
    pieces: list[str] = []
    total = 0
    truncated = False
    for page in pages[: limits.max_pages]:
        if time.monotonic() - start > limits.max_seconds:
            truncated = True
            break
        try:
            page_text = page.extract_text() or ""
        except Exception:
            page_text = ""
        pieces.append(page_text)
        total += len(page_text)
        if total >= limits.max_chars:
            truncated = True
            break

    text = "\n".join(pieces)
    if len(text) > limits.max_chars:
        text = text[: limits.max_chars]
        truncated = True
    return text, metadata, truncated


# ── Fallback content-stream scanner ──────────────────────────────────────────

def _extract_basic_streams(path: Path, limits: ExtractionLimits) -> ExtractionResult:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return ExtractionResult(error=f"Cannot read PDF: {exc}")

    metadata = _read_basic_metadata(raw)

    blob = raw
    inflated: list[bytes] = []
    for match in _STREAM_RE.finditer(raw):
        block = match.group(1).strip(b"\r\n")
        try:
            inflated.append(zlib.decompress(block))
        except zlib.error:
            continue
    if inflated:
        blob = raw + b"\n" + b"\n".join(inflated)

    pieces: list[str] = []
    total = 0
    truncated = False
    start = time.monotonic()

    for match in re.finditer(
        rb"\((?:\\.|[^\\()])*\)\s*Tj|\[(?:.*?)\]\s*TJ", blob, re.DOTALL
    ):
        if time.monotonic() - start > limits.max_seconds:
            truncated = True
            break

        chunk = match.group(0)
        if chunk.endswith(b"TJ"):
            inner = _TJ_ARRAY_RE.search(chunk)
            strings = _PAREN_RE.findall(inner.group(1)) if inner else []
        else:
            strings = [chunk[: chunk.rfind(b")") + 1]]

        for raw_string in strings:
            decoded = _decode_pdf_string(raw_string)
            if decoded:
                pieces.append(decoded)
                total += len(decoded)
        if total >= limits.max_chars:
            truncated = True
            break

    text = clean_text(" ".join(pieces))
    if len(text) > limits.max_chars:
        text = text[: limits.max_chars]
        truncated = True
    return ExtractionResult(text=text, metadata=metadata, truncated=truncated)


def _read_basic_metadata(raw: bytes) -> dict[str, str]:
    metadata: dict[str, str] = {}
    lowered: dict[str, str] = {}
    # PDF metadata keys are case-insensitive; normalise the interesting ones.
    for match in _META_RE.finditer(raw[:64_000]):
        key = match.group(1).decode("ascii", "ignore").lower()
        value = _decode_pdf_string(b"(" + match.group(2) + b")")
        if value:
            lowered[key] = clean_text(value)
    for key in ("title", "author", "subject", "keywords", "creator"):
        if key in lowered:
            metadata[key] = lowered[key]
    return metadata


def _decode_pdf_string(raw: bytes) -> str:
    if len(raw) < 2:
        return ""
    body = raw[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        byte = body[i]
        if byte == 0x5C and i + 1 < len(body):  # backslash escape
            nxt = body[i + 1]
            if nxt in _PDF_ESCAPES:
                out.append(_PDF_ESCAPES[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:  # octal escape
                j = i + 1
                digits = bytearray()
                while j < len(body) and len(digits) < 3 and 0x30 <= body[j] <= 0x37:
                    digits.append(body[j])
                    j += 1
                try:
                    out.append(int(digits, 8) & 0xFF)
                except ValueError:
                    pass
                i = j
                continue
            i += 2
            continue
        out.append(byte)
        i += 1
    return out.decode("latin-1", errors="ignore")
