"""Export a public website as a few big text files (plus PDFs) for manual upload.

Why this exists: the dashboard crawler only runs on domains the staff have PROVEN they own.
For a local demo of someone else's public site you can instead export its pages to files and
upload them on the Sources page. This module reuses the same polite, SSRF-safe fetcher and the
same HTML-to-text code as the crawler (robots.txt is obeyed), and it writes COVERAGE.md so you
can see exactly what was and was not captured.

Nothing here touches the database.
"""

import hashlib
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from app.core.config import Settings
from app.rag.htmltext import extract
from app.services.crawler import (
    CrawledPage,
    CrawlReport,
    FetchError,
    Robots,
    SafeFetcher,
    _load_robots,
    _sitemap_urls,
    crawl,
    domain_of,
    normalize_url,
)

MAX_FILE_CHARS = 300_000  # one upload file stays small enough to ingest quickly on a CPU
MIN_PAGES_FOR_BOILERPLATE = 8
BOILERPLATE_SHARE = 0.4
THIN_CHARS = 300
STALE_YEARS = ("2019", "2020", "2021", "2022", "2023", "2024")

# (key, file number, title). The file number keeps the upload order sensible.
GROUPS: dict[str, tuple[str, str]] = {
    "admissions": ("01", "Admissions, eligibility, fees, scholarships and FAQ"),
    "schools-programs": ("02", "Schools and programs"),
    "faculty-leadership": ("03", "Faculty, leadership and deans"),
    "student-life-placements": ("04", "Student life, campus, internships and placements"),
    "about-research-policies": ("05", "About, research, policies and contact"),
    "other": ("06", "Other pages"),
    "news-blogs": ("99", "News, events and blogs (optional, can be old)"),
}

_NEWS = {"blog", "blogs", "news", "events", "event", "post", "posts", "press", "kit"}
_FACULTY = {
    "faculty",
    "team",
    "leadership",
    "leaders",
    "chancellor",
    "chancellors",
    "dean",
    "letter",
}
_ADMISSIONS = {
    "admission", "admissions", "eligibility", "apply", "fee", "fees", "scholarship",
    "scholarships", "faq", "cat", "financial", "registration", "schedule", "selection",
}  # fmt: skip
_LIFE = {
    "student", "life", "placement", "placements", "internship", "hostel", "campus", "clubs",
    "library", "sports", "alumni", "recruiters",
}  # fmt: skip
_ABOUT = {
    "about", "overview", "act", "trust", "research", "centre", "center", "iqac", "internal",
    "policy", "policies", "contact", "careers", "naac", "nirf", "ugc", "anti", "ragging",
    "posh", "regulations", "publication",
}  # fmt: skip
_CONTACTISH = re.compile(
    r"@|\+\d{2}|\b\d{4,5}[\s-]?\d{3,}\b|\bRoad\b|\bChennai\b|\bEmail\b|\bPhone\b|\bEnquiry\b"
    r"|\bAddress\b",
    re.I,
)
_YEAR = re.compile(r"\b(" + "|".join(STALE_YEARS) + r")\b")
_FEE = re.compile(
    r"application\s+fee[^.\n]{0,80}?(?:rs\.?|inr|₹)\s*([\d,]{3,9})", re.I
)  # e.g. "application fee of INR 500"


# --------------------------------------------------------------------------- grouping
def group_for(url: str) -> str:
    path = urlsplit(url).path.lower() or "/"
    if path in ("/", "/new-homepage", "/home-old"):
        return "about-research-policies"
    if path.startswith(("/schools/", "/program/", "/programs/")) or "school-of" in path:
        return "schools-programs"
    tokens = set(re.split(r"[^a-z0-9]+", path)) - {""}
    for key, words in (
        ("news-blogs", _NEWS),
        ("faculty-leadership", _FACULTY),
        ("admissions", _ADMISSIONS),
        ("student-life-placements", _LIFE),
        ("about-research-policies", _ABOUT),
    ):
        if tokens & words:
            return key
    return "other"


# --------------------------------------------------------------------------- text cleanup
def strip_boilerplate(pages: list[CrawledPage]) -> tuple[list[CrawledPage], list[str]]:
    """Remove lines that repeat on many pages (menus, footers).

    Returns (cleaned pages, site-wide contact-like lines kept once). Contact details such as the
    address, e-mail and phone numbers are kept once instead of being thrown away.
    """
    if len(pages) < MIN_PAGES_FOR_BOILERPLATE:
        return pages, []
    counts: Counter[str] = Counter()
    for p in pages:
        counts.update({ln.strip() for ln in p.text.split("\n") if _plain(ln)})
    limit = max(5, math.ceil(len(pages) * BOILERPLATE_SHARE))
    boiler = {ln for ln, c in counts.items() if c >= limit and len(ln) <= 300}
    kept_once: list[str] = []
    cleaned: list[CrawledPage] = []
    for p in pages:
        out: list[str] = []
        for ln in p.text.split("\n"):
            s = ln.strip()
            if s in boiler:
                if _CONTACTISH.search(s) and s not in kept_once:
                    kept_once.append(s)
                continue
            out.append(ln)
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
        cleaned.append(CrawledPage(p.url, p.title, text, p.content_hash))
    return cleaned, kept_once


def _plain(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("#")


def _with_source(page: CrawledPage) -> str:
    first, _, rest = page.text.partition("\n")
    if first.startswith("# "):
        return f"{first}\nSource: {page.url}\n{rest}".rstrip()
    return f"# {page.title or page.url}\nSource: {page.url}\n{page.text}".rstrip()


def build_files(
    pages: list[CrawledPage], sitewide: list[str], name: str, today: date
) -> dict[str, str]:
    """Return {file name: text}. Big groups are split into parts (never inside a page)."""
    header = f"{name} - {{title}}\nExported from the public website on {today.isoformat()}.\n\n"
    files: dict[str, str] = {}
    if sitewide:
        body = "\n".join(sitewide)
        files["00-sitewide-contact.txt"] = (
            header.format(title="Contact details shown on every page") + body + "\n"
        )
    by_group: dict[str, list[CrawledPage]] = {}
    for p in sorted(pages, key=lambda p: p.url):
        by_group.setdefault(group_for(p.url), []).append(p)
    for key, (num, title) in GROUPS.items():
        group = by_group.get(key)
        if not group:
            continue
        parts: list[list[str]] = [[]]
        size = 0
        for p in group:
            block = _with_source(p)
            if size and size + len(block) > MAX_FILE_CHARS:
                parts.append([])
                size = 0
            parts[-1].append(block)
            size += len(block)
        for i, blocks in enumerate(parts, 1):
            suffix = f"-part{i}" if len(parts) > 1 else ""
            files[f"{num}-{key}{suffix}.txt"] = (
                header.format(title=title) + "\n\n".join(blocks) + "\n"
            )
    return files


# --------------------------------------------------------------------------- fetching
class RecordingFetcher(SafeFetcher):
    """SafeFetcher that remembers every request and every PDF link it sees on a page."""

    def __init__(self, *args, progress: Callable[[str], None] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.log: list[tuple[str, int | str]] = []
        self.pdf_links: dict[str, tuple[str, str]] = {}  # pdf url -> (page url, anchor text)
        self.progress = progress

    def fetch(self, url, *args, **kwargs):
        try:
            res = super().fetch(url, *args, **kwargs)
        except FetchError as e:
            self.log.append((url, "error"))
            self._say(f"error  {url}  ({e})")
            raise
        self.log.append((url, res.status))
        self._say(f"{res.status}  {url}")
        if res.status == 200 and "html" in res.content_type:
            for href, text in extract(res.text).links:
                full = urljoin(res.url, href.strip())
                parts = urlsplit(full)
                if parts.scheme in ("http", "https") and parts.path.lower().endswith(".pdf"):
                    old = self.pdf_links.get(full)
                    if old is None or (not old[1] and text.strip()):
                        self.pdf_links[full] = (res.url, text.strip())
        return res

    def _say(self, msg: str) -> None:
        if self.progress:
            self.progress(f"[{len(self.log)}] {msg}")


@dataclass
class PdfResult:
    url: str
    page: str
    file: str = ""
    status: str = ""  # saved | blocked_by_robots | failed | too_big | not_a_pdf


@dataclass
class ExportResult:
    pages: list[CrawledPage] = field(default_factory=list)
    report: CrawlReport = field(default_factory=CrawlReport)
    files: dict[str, int] = field(default_factory=dict)  # file name -> characters
    pdfs: list[PdfResult] = field(default_factory=list)
    sitemap_urls: set[str] = field(default_factory=set)
    blocked_by_robots: bool = False
    out_dir: Path | None = None


def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]
    return s or fallback


def _sitemap(fetcher: SafeFetcher, start: str, settings: Settings) -> set[str]:
    p = urlsplit(start)
    rep = CrawlReport()
    robots = _load_robots(fetcher, f"{p.scheme}://{p.netloc}", settings, rep)
    domain = domain_of(start)
    locs = [u for u in robots.sitemaps if domain_of(u) == domain] or [
        urljoin(start, "/sitemap.xml")
    ]
    found: set[str] = set()
    for sm in locs[:3]:
        for loc in _sitemap_urls(fetcher, sm, domain):
            n = normalize_url(loc)
            if n:
                found.add(n)
    return found


def _download_pdfs(
    fetcher: RecordingFetcher, settings: Settings, out_dir: Path, max_pdfs: int
) -> list[PdfResult]:
    results: list[PdfResult] = []
    robots_cache: dict[str, Robots] = {}
    limit = settings.max_upload_mb * 1024 * 1024
    used: set[str] = set()
    for url, (page, anchor) in list(fetcher.pdf_links.items())[:max_pdfs]:
        res = PdfResult(url=url, page=page)
        results.append(res)
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in robots_cache:
            robots_cache[origin] = _load_robots(fetcher, origin, settings, CrawlReport())
            fetcher.set_delay(p.netloc.lower(), robots_cache[origin].delay)
        if not robots_cache[origin].allowed(url):
            res.status = "blocked_by_robots"
            continue
        try:
            r = fetcher.fetch(url, accept=("application/pdf", "application/octet-stream"),
                              max_bytes=limit)  # fmt: skip
        except FetchError as e:
            res.status = f"failed ({str(e)[:80]})"
            continue
        if r.status != 200:
            res.status = f"failed (HTTP {r.status})"
        elif not r.body.startswith(b"%PDF"):
            res.status = "not_a_pdf"
        else:
            base = _slug(anchor, "") or _slug(Path(p.path).stem, "document")
            fname = f"{base}.pdf"
            if fname in used:
                fname = f"{base}-{hashlib.sha1(url.encode()).hexdigest()[:6]}.pdf"
            used.add(fname)
            (out_dir / "pdfs").mkdir(parents=True, exist_ok=True)
            (out_dir / "pdfs" / fname).write_bytes(r.body)
            res.file, res.status = fname, "saved"
    return results


# --------------------------------------------------------------------------- the whole job
def export_site(
    fetcher: RecordingFetcher,
    start_url: str,
    out_dir: Path,
    name: str,
    max_pages: int = 300,
    max_pdfs: int = 40,
    today: date | None = None,
) -> ExportResult:
    settings = fetcher.settings
    today = today or date.today()
    result = ExportResult(out_dir=out_dir)
    start = normalize_url(start_url)
    if start is None:
        result.report.error("The start URL is not valid.")
        return result

    result.sitemap_urls = _sitemap(fetcher, start, settings)
    pages, report = crawl(start, fetcher, settings, max_pages)
    result.report = report
    result.blocked_by_robots = not pages and report.skipped.get("robots", 0) > 0

    pages, sitewide = strip_boilerplate(pages)
    pages = [p for p in pages if len(p.text) >= 40]
    result.pages = pages

    out_dir.mkdir(parents=True, exist_ok=True)
    _clean_old_output(out_dir)
    if max_pdfs > 0 and not result.blocked_by_robots:
        result.pdfs = _download_pdfs(fetcher, settings, out_dir, max_pdfs)
    files = build_files(pages, sitewide, name, today)
    for fname, text in files.items():
        (out_dir / fname).write_text(text, encoding="utf-8", newline="\n")
        result.files[fname] = len(text)
    (out_dir / "COVERAGE.md").write_text(
        coverage_report(result, fetcher, name, today), encoding="utf-8", newline="\n"
    )
    return result


def _clean_old_output(out_dir: Path) -> None:
    for f in out_dir.glob("[0-9][0-9]-*.txt"):
        f.unlink()
    cov = out_dir / "COVERAGE.md"
    if cov.exists():
        cov.unlink()
    for f in (out_dir / "pdfs").glob("*.pdf") if (out_dir / "pdfs").is_dir() else []:
        f.unlink()


# --------------------------------------------------------------------------- the cross-check
def _fee_conflict(pages: list[CrawledPage]) -> dict[str, list[str]]:
    amounts: dict[str, list[str]] = {}
    for p in pages:
        for m in _FEE.finditer(p.text):
            amounts.setdefault(m.group(1).replace(",", ""), []).append(p.url)
    return amounts if len(amounts) > 1 else {}


def coverage_report(result: ExportResult, fetcher: RecordingFetcher, name: str, today: date) -> str:
    saved = {p.url for p in result.pages}
    statuses = {u: s for u, s in fetcher.log}
    rep = result.report
    L: list[str] = [f"# Coverage report - {name}", f"Exported on {today.isoformat()}.", ""]
    L += ["## Summary", ""]
    L += [f"- Pages listed in the site's sitemap: {len(result.sitemap_urls)}"]
    L += [f"- Pages fetched: {rep.fetched}", f"- Pages saved to text files: {len(result.pages)}"]
    if rep.skipped:
        L += ["- Skipped: " + ", ".join(f"{k} {v}" for k, v in sorted(rep.skipped.items()))]
    pdf_ok = sum(1 for p in result.pdfs if p.status == "saved")
    L += [f"- PDFs found: {len(result.pdfs)}, saved: {pdf_ok}", ""]
    if result.blocked_by_robots:
        L += ["**The site's robots.txt does not allow crawling, so nothing was exported.**", ""]
    for e in rep.errors:
        L.append(f"- Problem: {e}")
    if rep.errors:
        L.append("")

    L += ["## Files to upload (Sources page, one at a time, in this order)", ""]
    for fname in sorted(result.files):
        L.append(f"- {fname} ({result.files[fname] // 1000} thousand characters)")
    L.append("")

    L += ["## Pages saved, by file", ""]
    by_group: dict[str, list[CrawledPage]] = {}
    for p in sorted(result.pages, key=lambda p: p.url):
        by_group.setdefault(group_for(p.url), []).append(p)
    for key, (_num, title) in GROUPS.items():
        if key in by_group:
            L += [f"### {title} ({len(by_group[key])} pages)", ""]
            L += [f"- {p.url} ({len(p.text)} characters)" for p in by_group[key]]
            L.append("")

    missing = sorted(u for u in result.sitemap_urls if u not in saved)
    L += ["## In the sitemap but NOT saved", ""]
    if not missing:
        L += ["Nothing is missing: every sitemap page was saved.", ""]
    for u in missing:
        st = statuses.get(u)
        if st is None:
            why = "not fetched (page limit reached or filtered out)"
        elif st == 200:
            why = "fetched, but no readable text, a duplicate of another page, or marked noindex"
        else:
            why = f"fetch result: {st}"
        L.append(f"- {u} - {why}")
    if missing:
        L.append("")

    thin = [p for p in result.pages if len(p.text) < THIN_CHARS]
    L += ["## Pages with very little text (might be images or script-only)", ""]
    L += [f"- {p.url} ({len(p.text)} characters)" for p in thin] or ["None.", ""]
    L.append("")

    L += ["## Possibly out of date (mention years 2019-2024)", ""]
    stale = []
    for p in result.pages:
        m = _YEAR.search(p.text)
        if m:
            a = max(0, m.start() - 50)
            stale.append(f"- {p.url} - ...{p.text[a : m.end() + 40].replace(chr(10), ' ')}...")
    L += stale[:40] or ["None found.", ""]
    if len(stale) > 40:
        L.append(f"- ... and {len(stale) - 40} more")
    L.append("")

    L += ["## Conflicting facts to check by hand", ""]
    conflict = _fee_conflict(result.pages)
    if conflict:
        L.append("The application fee is written with different amounts:")
        for amount, urls in sorted(conflict.items()):
            L.append(f"- {amount}: {', '.join(sorted(set(urls))[:4])}")
    else:
        L.append("No conflicting application fee found.")
    L.append("")

    L += ["## PDFs", ""]
    for p in result.pdfs:
        L.append(
            f"- {p.url} (linked from {p.page}) - {p.status}"
            + (f" -> pdfs/{p.file}" if p.file else "")
        )
    if not result.pdfs:
        L.append("No PDF links found.")
    L += [
        "",
        "## What this export can NOT see",
        "",
        "- Text that exists only inside images, videos or script-loaded widgets.",
        "- Pages behind a login, noindex pages, and anything robots.txt does not allow.",
        "- Anything the site changed after the export date above.",
        "",
    ]
    return "\n".join(L)
