"""
EPUB text extraction using only the Python standard library.

An EPUB is a ZIP archive containing an OPF package document which lists the
reading order (the "spine").  We locate the OPF through META-INF/container.xml,
read the spine documents in order, strip their HTML tags and concatenate the
result.  If the spine cannot be parsed we fall back to reading every XHTML/HTML
entry in the archive.
"""
from __future__ import annotations
import posixpath
import time
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from app.core.extraction.base import ExtractionLimits, ExtractionResult, clean_text

_SKIP_TAGS = {"script", "style", "head", "title"}
_BLOCK_TAGS = {
    "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "blockquote", "pre",
}


def extract(path: Path, limits: ExtractionLimits) -> ExtractionResult:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            opf_path = _find_opf(archive, names)
            if opf_path is None:
                return _extract_all_html(archive, names, limits)

            metadata, spine_paths = _parse_opf(archive, opf_path)
            pieces: list[str] = []
            total = 0
            truncated = False
            start = time.monotonic()

            for name in spine_paths:
                if time.monotonic() - start > limits.max_seconds:
                    truncated = True
                    break
                try:
                    data = archive.read(name)
                except KeyError:
                    continue
                text = _html_to_text(data.decode("utf-8", errors="ignore"))
                if not text:
                    continue
                pieces.append(text)
                total += len(text)
                if total >= limits.max_chars:
                    truncated = True
                    break

            if not pieces:
                return _extract_all_html(archive, names, limits, metadata=metadata)

            text = clean_text(" ".join(pieces))
            if len(text) > limits.max_chars:
                text = text[: limits.max_chars]
                truncated = True
            return ExtractionResult(
                text=text, metadata=metadata, truncated=truncated
            )
    except (zipfile.BadZipFile, OSError) as exc:
        return ExtractionResult(error=f"Cannot read EPUB: {exc}")


def _find_opf(archive: zipfile.ZipFile, names: set[str]) -> str | None:
    if "META-INF/container.xml" in names:
        try:
            root = ET.fromstring(archive.read("META-INF/container.xml"))
            for element in root.iter():
                if _local_name(element.tag) == "rootfile":
                    full_path = element.attrib.get("full-path")
                    if full_path and full_path in names:
                        return full_path
        except (ET.ParseError, KeyError):
            pass

    for name in sorted(names):
        if name.lower().endswith(".opf"):
            return name
    return None


def _parse_opf(
    archive: zipfile.ZipFile, opf_path: str
) -> tuple[dict[str, str], list[str]]:
    metadata: dict[str, str] = {}
    try:
        root = ET.fromstring(archive.read(opf_path))
    except (ET.ParseError, KeyError):
        return metadata, []

    base = posixpath.dirname(opf_path)
    manifest: dict[str, str] = {}
    spine_ids: list[str] = []

    for element in root.iter():
        tag = _local_name(element.tag)
        if tag == "item":
            item_id = element.attrib.get("id")
            href = element.attrib.get("href")
            if item_id and href:
                manifest[item_id] = href
        elif tag == "itemref":
            idref = element.attrib.get("idref")
            if idref:
                spine_ids.append(idref)
        elif tag in ("title", "creator", "subject", "description"):
            if tag not in metadata and element.text:
                metadata[tag] = clean_text(element.text)

    spine_paths: list[str] = []
    for idref in spine_ids:
        href = manifest.get(idref)
        if not href:
            continue
        spine_paths.append(
            posixpath.normpath(posixpath.join(base, unquote(href)))
        )
    return metadata, spine_paths


def _extract_all_html(
    archive: zipfile.ZipFile,
    names: set[str],
    limits: ExtractionLimits,
    metadata: dict[str, str] | None = None,
) -> ExtractionResult:
    pieces: list[str] = []
    total = 0
    truncated = False
    start = time.monotonic()
    for name in sorted(names):
        if not name.lower().endswith((".xhtml", ".html", ".htm")):
            continue
        if time.monotonic() - start > limits.max_seconds:
            truncated = True
            break
        try:
            data = archive.read(name)
        except KeyError:
            continue
        text = _html_to_text(data.decode("utf-8", errors="ignore"))
        if not text:
            continue
        pieces.append(text)
        total += len(text)
        if total >= limits.max_chars:
            truncated = True
            break

    text = clean_text(" ".join(pieces))
    if len(text) > limits.max_chars:
        text = text[: limits.max_chars]
        truncated = True
    return ExtractionResult(
        text=text, metadata=metadata or {}, truncated=truncated
    )


class _HtmlTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._pieces: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self._pieces.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self._pieces.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data.strip():
            self._pieces.append(data)

    def text(self) -> str:
        return clean_text(" ".join(self._pieces))


def _html_to_text(html: str) -> str:
    parser = _HtmlTextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        return ""
    return parser.text()


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag
