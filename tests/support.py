"""Shared helpers for Milestone 3 tests (config stub + document builders)."""
from __future__ import annotations
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

DEFAULT_SETTINGS = {
    "auto_confirm_threshold": 0.72,
    "suggest_threshold": 0.45,
    "max_file_size_mb": 50,
    "max_pages_to_analyze": 10,
    "max_chars_to_extract": 5000,
    "max_extraction_seconds": 10.0,
    "max_workers": 2,
    "temp_extensions": [".part", ".crdownload"],
    "min_stable_duration": 0.2,
    "stability_poll_interval": 0.05,
}


class StubConfig:
    """Minimal AppConfig-compatible object for deterministic tests."""

    def __init__(self, **overrides):
        self._values = dict(DEFAULT_SETTINGS)
        self._values.update(overrides)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value):
        self._values[key] = value


# ── Document builders ─────────────────────────────────────────────────────────

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(
    path: Path,
    paragraphs: list[str],
    title: str | None = None,
    author: str | None = None,
) -> Path:
    body = "".join(
        f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"
        for text in paragraphs
    )
    document = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>{body}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", document)
        if title or author:
            core_parts = []
            if title:
                core_parts.append(f"<dc:title>{escape(title)}</dc:title>")
            if author:
                core_parts.append(f"<dc:creator>{escape(author)}</dc:creator>")
            core = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<cp:coreProperties '
                'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/">'
                + "".join(core_parts)
                + "</cp:coreProperties>"
            )
            archive.writestr("docProps/core.xml", core)
    return path


def make_epub(path: Path, body: str, title: str | None = None) -> Path:
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="content.opf" '
        'media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    title_xml = f"<dc:title>{escape(title)}</dc:title>" if title else ""
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"{title_xml}</metadata>"
        "<manifest>"
        '<item id="c1" href="chapter1.xhtml" '
        'media-type="application/xhtml+xml"/>'
        "</manifest>"
        '<spine><itemref idref="c1"/></spine></package>'
    )
    chapter = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<html><body><p>{escape(body)}</p></body></html>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("content.opf", opf)
        archive.writestr("chapter1.xhtml", chapter)
    return path


def make_pdf(path: Path, text: str) -> Path:
    """Write a tiny, valid PDF with a single line of text (Helvetica)."""
    escaped = (
        text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    )
    content = f"BT /F1 18 Tf 20 250 Td ({escaped}) Tj ET".encode("latin-1")

    objects = {
        1: "<< /Type /Catalog /Pages 2 0 R >>",
        2: "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] "
            "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        4: (
            f"<< /Length {len(content)} >>\nstream\n"
            + content.decode("latin-1")
            + "\nendstream"
        ),
        5: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }

    data = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in range(1, 6):
        offsets[number] = len(data)
        data += f"{number} 0 obj\n{objects[number]}\nendobj\n".encode("latin-1")

    xref_offset = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    for number in range(1, 6):
        data += f"{offsets[number]:010d} 00000 n \n".encode("ascii")
    data += (
        f"trailer\n<< /Size 6 /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    path.write_bytes(bytes(data))
    return path
