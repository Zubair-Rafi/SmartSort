"""
DOCX text extraction using only the Python standard library.

A .docx file is an OPC (Open Packaging Conventions) ZIP archive:

    word/document.xml   — the document body
    docProps/core.xml   — title / author / subject metadata

We parse the WordprocessingML with xml.etree and concatenate every ``w:t``
text run.  This avoids a heavy dependency on python-docx while remaining
correct for ordinary documents.
"""
from __future__ import annotations
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from app.core.extraction.base import ExtractionLimits, ExtractionResult, clean_text

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_CORE_TAGS = {
    "title": "title",
    "creator": "author",
    "subject": "subject",
    "keywords": "keywords",
    "description": "description",
}


def extract(path: Path, limits: ExtractionLimits) -> ExtractionResult:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "word/document.xml" not in names:
                return ExtractionResult(
                    error="Not a valid DOCX file (missing word/document.xml)."
                )
            document_xml = archive.read("word/document.xml")
            core_xml = (
                archive.read("docProps/core.xml")
                if "docProps/core.xml" in names
                else b""
            )
    except (zipfile.BadZipFile, OSError) as exc:
        return ExtractionResult(error=f"Cannot read DOCX: {exc}")

    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError as exc:
        return ExtractionResult(error=f"Corrupt DOCX XML: {exc}")

    pieces: list[str] = []
    total = 0
    truncated = False
    for element in root.iter():
        tag = _local_name(element.tag)
        if tag == "t" and element.text:
            pieces.append(element.text)
            total += len(element.text)
            if total >= limits.max_chars:
                truncated = True
                break
        elif tag in ("p", "br", "tab"):
            pieces.append("\n" if tag == "p" else " ")

    text = "".join(pieces)
    if len(text) > limits.max_chars:
        text = text[: limits.max_chars]
        truncated = True

    return ExtractionResult(
        text=clean_text(text),
        metadata=_core_metadata(core_xml),
        truncated=truncated,
    )


def _core_metadata(raw: bytes) -> dict[str, str]:
    if not raw:
        return {}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return {}

    metadata: dict[str, str] = {}
    for element in root.iter():
        key = _CORE_TAGS.get(_local_name(element.tag))
        if key and key not in metadata and element.text:
            metadata[key] = clean_text(element.text)
    return metadata


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag
