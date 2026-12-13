"""Split parsed pages into overlapping, heading-aware chunks.

Why heading-aware: a chunk saying "Annual fee: 1,20,000" is useless unless the retriever also
knows it belongs to "Fee Structure > B.Tech CSE". The nearest heading is stored with each chunk
and prepended to the text that gets embedded.
"""

import re
from dataclasses import dataclass

from app.rag.parsers import ParsedPage

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


@dataclass
class TextChunk:
    content: str
    page: int | None
    heading: str | None

    @property
    def embed_text(self) -> str:
        """What gets embedded: heading context + content."""
        return f"{self.heading}\n{self.content}" if self.heading else self.content


def _split_long(block: str, size: int) -> list[str]:
    """Break an oversized block on sentence boundaries, then on words as a last resort."""
    pieces, current = [], ""
    for sent in _SENTENCE_SPLIT.split(block):
        if len(sent) > size:  # one huge "sentence": split on words
            if current:
                pieces.append(current)
                current = ""
            words, buf = sent.split(), ""
            for w in words:
                if buf and len(buf) + 1 + len(w) > size:
                    pieces.append(buf)
                    buf = w
                else:
                    buf = f"{buf} {w}".strip()
            if buf:
                pieces.append(buf)
            continue
        if current and len(current) + 1 + len(sent) > size:
            pieces.append(current)
            current = sent
        else:
            current = f"{current} {sent}".strip()
    if current:
        pieces.append(current)
    return pieces


def _tail(text: str, overlap: int) -> str:
    """Last ~overlap characters of text, starting at a word boundary."""
    if overlap <= 0 or len(text) <= overlap:
        return text if overlap > 0 else ""
    tail = text[-overlap:]
    cut = tail.find(" ")
    return tail[cut + 1 :] if cut != -1 else tail


def chunk_pages(pages: list[ParsedPage], size: int = 1000, overlap: int = 150) -> list[TextChunk]:
    if overlap >= size:
        raise ValueError("overlap must be smaller than chunk size")

    chunks: list[TextChunk] = []
    heading_stack: list[tuple[int, str]] = []

    def current_heading() -> str | None:
        return " > ".join(t for _, t in heading_stack) or None

    def emit(text: str, page_no: int | None, heading: str | None) -> None:
        text = text.strip()
        if text:
            chunks.append(TextChunk(text, page_no, heading))

    for page in pages:
        buf = ""
        buf_heading = current_heading()

        for raw in re.split(r"\n\s*\n", page.text):
            block = raw.strip()
            if not block:
                continue

            m = _MD_HEADING.match(block.split("\n", 1)[0])
            if m:
                # A heading closes the running chunk and updates the heading path.
                emit(buf, page.page, buf_heading)
                buf = ""
                level, title = len(m.group(1)), m.group(2)
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))
                buf_heading = current_heading()
                rest = block.split("\n", 1)[1].strip() if "\n" in block else ""
                if not rest:
                    continue
                block = rest

            parts = _split_long(block, size) if len(block) > size else [block]
            for part in parts:
                if buf and len(buf) + 2 + len(part) > size:
                    emit(buf, page.page, buf_heading)
                    buf = _tail(buf, overlap)  # carry a little context into the next chunk
                buf = f"{buf}\n\n{part}".strip() if buf else part
        emit(buf, page.page, buf_heading)

    # Drop exact duplicates (e.g. boilerplate repeated on every page); they only add noise.
    seen: set[tuple] = set()
    result = []
    for c in chunks:
        key = (c.page, c.heading, c.content)
        if key not in seen:
            seen.add(key)
            result.append(c)
    return result
