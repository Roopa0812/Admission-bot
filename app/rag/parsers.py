"""Turn uploaded files into plain text pages.

Supported: PDF (text-based), DOCX, TXT, MD, CSV. Scanned PDFs need OCR (planned for a later phase).
DOCX is read with the standard library only, so there are no extra native dependencies.
"""

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".csv"}

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class ParseError(Exception):
    """The file could not be turned into usable text. The message is safe to show to staff."""


@dataclass
class ParsedPage:
    text: str
    page: int | None = None  # 1-based page number for PDFs, None otherwise


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_text(data: bytes) -> list[ParsedPage]:
    text = _clean(_decode(data))
    return [ParsedPage(text)] if text else []


def parse_csv(data: bytes) -> list[ParsedPage]:
    """Each row becomes 'Header: value | Header: value' so every row is self-describing."""
    rows = list(csv.reader(io.StringIO(_decode(data))))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        return parse_text(data)
    header = [h.strip() or f"column_{i + 1}" for i, h in enumerate(rows[0])]
    lines = []
    for r in rows[1:]:
        cells = [
            f"{header[i]}: {c.strip()}" for i, c in enumerate(r) if i < len(header) and c.strip()
        ]
        if cells:
            lines.append(" | ".join(cells))
    text = "\n\n".join(lines)  # blank line between rows so the chunker never splits a row
    return [ParsedPage(text)] if text else []


def parse_docx(data: bytes) -> list[ParsedPage]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml_bytes = z.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as e:
        raise ParseError("This does not look like a valid .docx file.") from e

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ParseError("The .docx content is corrupted.") from e

    def para_text(p: ET.Element) -> str:
        parts = []
        for node in p.iter():
            if node.tag == f"{_W}t" and node.text:
                parts.append(node.text)
            elif node.tag in (f"{_W}tab",):
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        return "".join(parts).strip()

    def heading_level(p: ET.Element) -> int | None:
        style = p.find(f"{_W}pPr/{_W}pStyle")
        if style is None:
            return None
        val = style.get(f"{_W}val", "")
        m = re.fullmatch(r"(?i)heading\s*(\d)", val)
        if m:
            return int(m.group(1))
        return 1 if val.lower() == "title" else None

    body = root.find(f"{_W}body")
    if body is None:
        raise ParseError("The .docx file has no readable content.")

    blocks: list[str] = []
    for child in body:
        if child.tag == f"{_W}p":
            t = para_text(child)
            if not t:
                continue
            level = heading_level(child)
            blocks.append(f"{'#' * level} {t}" if level else t)
        elif child.tag == f"{_W}tbl":
            for row in child.iter(f"{_W}tr"):
                cells = []
                for cell in row.findall(f"{_W}tc"):
                    cells.append(
                        " ".join(filter(None, (para_text(p) for p in cell.iter(f"{_W}p"))))
                    )
                if any(cells):
                    blocks.append(" | ".join(cells))
    text = _clean("\n\n".join(blocks))
    return [ParsedPage(text)] if text else []


def parse_pdf(data: bytes) -> list[ParsedPage]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ParseError("This PDF is password-protected.")
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            text = _clean(page.extract_text() or "")
            if text:
                pages.append(ParsedPage(text, page=i))
    except ParseError:
        raise
    except (PyPdfError, ValueError, KeyError) as e:
        raise ParseError("This PDF could not be read; it may be corrupted.") from e
    if not pages:
        raise ParseError(
            "No text found in this PDF. It may be a scanned image; OCR support is planned."
        )
    return pages


def validate_signature(ext: str, data: bytes) -> None:
    """Cheap check that the file content matches its extension."""
    if ext == ".pdf" and not data.lstrip()[:5].startswith(b"%PDF"):
        raise ParseError("The file is named .pdf but is not a PDF.")
    if ext == ".docx" and not data.startswith(b"PK"):
        raise ParseError("The file is named .docx but is not a Word document.")


def parse_file(filename: str, data: bytes) -> list[ParsedPage]:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ParseError(
            f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )
    validate_signature(ext, data)
    if ext == ".pdf":
        pages = parse_pdf(data)
    elif ext == ".docx":
        pages = parse_docx(data)
    elif ext == ".csv":
        pages = parse_csv(data)
    else:
        pages = parse_text(data)
    if not pages:
        raise ParseError("The file contains no readable text.")
    return pages
