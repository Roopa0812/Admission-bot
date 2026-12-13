"""Turn a web page's HTML into markdown-ish text that the chunker understands.

Only the standard library is used (html.parser), so there is nothing extra to install.

Output conventions (they match app/rag/chunking.py, which splits on '#' headings):
    <title>         ->  "# Title"
    <h1> .. <h6>    ->  "## ..", "### ..", ... (capped at six #)
    <li>            ->  "- item"
    <tr>            ->  "cell | cell | cell"  (one line per table row)
    everything else ->  paragraphs separated by blank lines

Dropped completely: script, style, nav, footer, aside, form and similar page chrome. Links are
still collected from those areas, because the navigation menu is exactly where a crawler finds
the other pages of the site.
"""

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

_SKIP_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "iframe",
        "object",
        "nav",
        "footer",
        "aside",
        "form",
        "select",
        "button",
    }  # fmt: skip
)
_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "main",
        "header",
        "ul",
        "ol",
        "dl",
        "dt",
        "dd",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "blockquote",
        "pre",
        "figure",
        "figcaption",
        "address",
        "details",
        "summary",
        "fieldset",
        "hr",
        "caption",
    }  # fmt: skip
)
_HEADINGS = {"h1": 2, "h2": 3, "h3": 4, "h4": 5, "h5": 6, "h6": 6}
_WS = re.compile(r"\s+")


def _collapse(text: str) -> str:
    return _WS.sub(" ", text).strip()


@dataclass
class ExtractedPage:
    title: str = ""
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)  # (raw href, anchor text)
    noindex: bool = False  # <meta name="robots" content="noindex">
    nofollow: bool = False
    meta: dict[str, str] = field(default_factory=dict)  # lower-cased meta name -> content


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = ExtractedPage()
        self.items: list[tuple[str, str]] = []  # (kind, text) with kind in h/p/li/tr
        self.cur: list[str] = []
        self.skip_depth = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.heading_prefix: str | None = None
        self.li_depth = 0
        self.row: list[str] | None = None
        self.link_href: str | None = None
        self.link_text: list[str] = []

    # ------------------------------------------------------------------ helpers
    def _take(self) -> str:
        text = _collapse("".join(self.cur))
        self.cur = []
        return text

    def _flush(self) -> None:
        text = self._take()
        if not text or self.heading_prefix is not None or self.row is not None:
            # Inside a heading or table row the text is collected by that element's end tag.
            if text:
                self.cur = [text, " "]
            return
        self.items.append(("li" if self.li_depth else "p", text))

    # ------------------------------------------------------------------ parser callbacks
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}

        if tag == "a" and a.get("href"):
            self.link_href, self.link_text = a["href"], []  # links count even inside nav/footer
        if tag == "meta":
            self._meta(a)
            return
        if tag == "title":
            self.in_title = True
            return
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return

        if tag in _HEADINGS:
            self._flush()
            self.heading_prefix = "#" * _HEADINGS[tag]
        elif tag == "li":
            self._flush()
            self.li_depth += 1
        elif tag == "tr":
            self._flush()
            self.row = []
        elif tag in ("td", "th"):
            if self.row is not None and self.cur:
                self.row.append(self._take())
        elif tag == "br":
            self.cur.append(" ")
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.link_href is not None:
            self.page.links.append((self.link_href, _collapse("".join(self.link_text))))
            self.link_href = None
        if tag == "title":
            self.in_title = False
            return
        if tag == "body":
            self.skip_depth = 0  # an unclosed <form> or <nav> must not swallow the rest
            return
        if tag in _SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return

        if tag in _HEADINGS and self.heading_prefix is not None:
            text = self._take()
            if text:
                self.items.append(("h", f"{self.heading_prefix} {text}"))
            self.heading_prefix = None
        elif tag == "li":
            text = self._take()
            if text:
                self.items.append(("li", f"- {text}"))
            self.li_depth = max(0, self.li_depth - 1)
        elif tag in ("td", "th"):
            if self.row is not None:
                cell = self._take()
                if cell:
                    self.row.append(cell)
        elif tag == "tr" and self.row is not None:
            tail = self._take()
            if tail:
                self.row.append(tail)
            if self.row:
                self.items.append(("tr", " | ".join(self.row)))
            self.row = None
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.link_href is not None:
            self.link_text.append(data)
        if not self.skip_depth:
            self.cur.append(data)

    def _meta(self, a: dict[str, str]) -> None:
        name = a.get("name", "").strip().lower()
        content = a.get("content", "")
        if not name:
            return
        self.page.meta[name] = content
        if name == "robots":
            directives = {d.strip() for d in content.lower().split(",")}
            if directives & {"noindex", "none"}:
                self.page.noindex = True
            if directives & {"nofollow", "none"}:
                self.page.nofollow = True

    # ------------------------------------------------------------------ result
    def result(self) -> ExtractedPage:
        self._flush()
        title = _collapse("".join(self.title_parts))
        blocks: list[str] = []
        if title:
            blocks.append(f"# {title}")
        group: list[str] = []
        group_kind = ""

        def close_group() -> None:
            nonlocal group, group_kind
            if group:
                blocks.append("\n".join(group))
            group, group_kind = [], ""

        for kind, text in self.items:
            if kind in ("li", "tr"):
                if group_kind != kind:
                    close_group()
                    group_kind = kind
                group.append(text)
            else:
                close_group()
                blocks.append(text)
        close_group()
        self.page.title = title
        self.page.text = "\n\n".join(blocks).strip()
        return self.page


def extract(html: str) -> ExtractedPage:
    """Parse HTML into text, links and robots/meta information. Never raises on bad markup."""
    parser = _Extractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - html.parser can choke on truly broken input
        pass  # keep whatever was parsed so far
    return parser.result()
