"""Text extraction and chunking."""

from __future__ import annotations

import json
import re
from pathlib import Path

_TAG = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.S | re.I)
_SPACE = re.compile(r"[ \t　]+")
_BLANK = re.compile(r"\n{3,}")


def _decode(data: bytes) -> str | None:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if b"\x00" in data[:8192]:
        return None  # binary
    for encoding in ("utf-8-sig", "cp932"):  # cp932: Shift_JIS files from Japanese Windows
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _pdf(path: Path) -> str | None:
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    reader = PdfReader(str(path))
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def _docx(path: Path) -> str | None:
    try:
        import docx
    except ImportError:
        return None
    document = docx.Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text for cell in row.cells))
    return "\n".join(parts)


def _ipynb(text: str) -> str:
    try:
        notebook = json.loads(text)
    except ValueError:
        return text
    return "\n\n".join("".join(cell.get("source", "")) for cell in notebook.get("cells", []))


def extract_text(path: Path) -> str | None:
    """Return the file's text, or None when it has none or needs a missing extra."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        text = _pdf(path)
    elif suffix == ".docx":
        text = _docx(path)
    else:
        text = _decode(path.read_bytes())
        if text is not None and suffix in (".html", ".htm", ".xml"):
            text = _TAG.sub(" ", text)
        elif text is not None and suffix == ".ipynb":
            text = _ipynb(text)
    if text is None:
        return None
    text = _BLANK.sub("\n\n", _SPACE.sub(" ", text.replace("\r\n", "\n"))).strip()
    return text or None


def chunk_text(text: str, size: int, overlap: int) -> list[tuple[int, str]]:
    """Split text into (start offset, chunk) pieces of about `size` characters.

    Character-based so it works for Japanese, which has no spaces. A cut prefers
    a paragraph break, then a line break, then a sentence end in the last third.
    """
    if size <= 0:
        raise ValueError("chunk size must be positive")
    overlap = max(0, min(overlap, size // 2))
    chunks: list[tuple[int, str]] = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + size, length)
        if end < length:
            window = text[start + size * 2 // 3:end]
            for marker in ("\n\n", "\n", "。", ". ", "！", "？", "! ", "? "):
                cut = window.rfind(marker)
                if cut != -1:
                    end = start + size * 2 // 3 + cut + len(marker)
                    break
        piece = text[start:end].strip()
        if piece:
            chunks.append((start, piece))
        if end >= length:
            break
        start = max(end - overlap, start + 1)
    return chunks
