"""Polite, SSRF-safe website crawler.

Safety rules (every network request goes through SafeFetcher):
  * http/https only, no user:password@ in URLs, standard ports only
  * the host is resolved and EVERY address must be public (no localhost, 10.x, 192.168.x,
    169.254.x cloud-metadata addresses, ...) unless SCRAPE_ALLOW_PRIVATE_HOSTS is on (demo only)
  * redirects are followed manually and each hop is validated again
  * limits on bytes, redirects and time; one request at a time with a delay per host
  * robots.txt is obeyed (4xx = allowed, 5xx/unreachable = not allowed, Crawl-delay honoured)

KNOWN LIMITATION (DNS rebinding): we resolve the host name to check it, then the HTTP library
resolves it again when it connects. A hostile DNS server could answer "public" the first time
and "private" the second. Closing that gap needs connecting to the checked IP directly. For a
tool where staff must first PROVE they own the domain, this risk is accepted and documented.
"""

import hashlib
import ipaddress
import logging
import re
import socket
import time
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from app.core.config import Settings
from app.rag.htmltext import extract

log = logging.getLogger(__name__)

Resolver = Callable[[str, int], list[str]]

_SKIP_EXT = (
    ".pdf .jpg .jpeg .png .gif .webp .svg .ico .bmp .zip .rar .7z .gz .tar .doc .docx .xls .xlsx "
    ".ppt .pptx .mp3 .mp4 .avi .mov .wmv .css .js .json .xml .woff .woff2 .ttf .eot .apk .exe .dmg"
).split()
_TRACKING = ("utm_", "fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "igshid", "_ga")
MIN_TEXT_CHARS = 40


class UnsafeURL(Exception):
    """The URL is not allowed to be fetched (message is safe to show to staff)."""


class FetchError(Exception):
    pass


# --------------------------------------------------------------------------- URL helpers
def normalize_url(url: str, base: str | None = None) -> str | None:
    """Canonical form of a page URL, or None if it should not be crawled at all."""
    try:
        url = urljoin(base, url.strip()) if base else url.strip()
        if len(url) > 2000:
            return None
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        if parts.username or parts.password:
            return None
        host = parts.hostname.lower()
        port = parts.port
        netloc = host if port in (None, 80, 443) else f"{host}:{port}"
        path = parts.path or "/"
        if path.lower().endswith(tuple(_SKIP_EXT)):
            return None
        query = urlencode(
            sorted(
                (k, v)
                for k, v in parse_qsl(parts.query, keep_blank_values=True)
                if not k.lower().startswith(_TRACKING)
            )
        )
        return urlunsplit((parts.scheme, netloc, path, query, ""))  # fragment dropped
    except ValueError:
        return None


def domain_of(url: str) -> str:
    """'https://www.Demo.edu:443/x' -> 'demo.edu'; non-default ports are kept ('localhost:9000')."""
    parts = urlsplit(url if "//" in url else f"//{url}")
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    try:
        port = parts.port
    except ValueError:
        port = None
    return host if port in (None, 80, 443) else f"{host}:{port}"


def default_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise UnsafeURL(f"Cannot resolve host '{host}'.") from e
    return list({info[4][0] for info in infos})


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped  # ::ffff:127.0.0.1 is still loopback
    return addr.is_global


def validate_url(url: str, settings: Settings, resolver: Resolver = default_resolver) -> None:
    """Raise UnsafeURL unless the URL may be fetched."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURL("Only http and https URLs are allowed.")
    if parts.username or parts.password:
        raise UnsafeURL("URLs with a username or password are not allowed.")
    host = parts.hostname
    if not host:
        raise UnsafeURL("The URL has no host name.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as e:
        raise UnsafeURL("The URL has an invalid port.") from e
    private_ok = settings.scrape_allow_private_hosts
    if port not in (80, 443) and not private_ok:
        raise UnsafeURL("Only the standard ports 80 and 443 are allowed.")
    addresses = resolver(host, port)  # always resolve, so '2130706433' or 'localhost' are caught
    if not addresses:
        raise UnsafeURL(f"Cannot resolve host '{host}'.")
    if not private_ok and not all(_is_public(a) for a in addresses):
        raise UnsafeURL("This address points to a private or internal network and is blocked.")


# --------------------------------------------------------------------------- robots.txt
@dataclass
class Robots:
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow?, pattern)
    delay: float = 0.0
    sitemaps: list[str] = field(default_factory=list)
    allow_all: bool = True
    disallow_all: bool = False

    def allowed(self, url: str) -> bool:
        if self.disallow_all:
            return False
        parts = urlsplit(url)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        best_len, best_allow = -1, True
        for allow, pattern in self.rules:
            if not pattern or not _rule_regex(pattern).match(target):
                continue  # "Disallow:" with nothing = allow everything
            if len(pattern) > best_len or (len(pattern) == best_len and allow):
                best_len, best_allow = len(pattern), allow
        return best_allow


def _rule_regex(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    body = re.escape(pattern.rstrip("$")).replace(r"\*", ".*")
    return re.compile(body + ("$" if anchored else ""))


def parse_robots(text: str, user_agent: str, max_delay: float = 10.0) -> Robots:
    token = user_agent.split("/")[0].split()[0].lower()
    groups: list[tuple[list[str], list[tuple[bool, str]], float]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    delay = 0.0
    in_rules = False
    sitemaps: list[str] = []

    def close() -> None:
        if agents:
            groups.append((list(agents), list(rules), delay))

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if in_rules:
                close()
                agents, rules, delay, in_rules = [], [], 0.0, False
            agents.append(value.lower())
        elif key in ("allow", "disallow"):
            in_rules = True
            rules.append((key == "allow", value))
        elif key == "crawl-delay":
            in_rules = True
            try:
                delay = float(value)
            except ValueError:
                pass
        elif key == "sitemap" and value:
            sitemaps.append(value)
    close()

    chosen = None
    best = -1
    for names, grp_rules, grp_delay in groups:
        for n in names:
            if n != "*" and n in token and len(n) > best:
                best, chosen = len(n), (grp_rules, grp_delay)
    if chosen is None:
        for names, grp_rules, grp_delay in groups:
            if "*" in names:
                chosen = (grp_rules, grp_delay)
                break
    r = Robots(sitemaps=sitemaps)
    if chosen:
        r.rules, r.delay = chosen[0], min(max(chosen[1], 0.0), max_delay)
    return r


# --------------------------------------------------------------------------- fetching
@dataclass
class FetchResult:
    url: str  # final URL after redirects
    status: int
    content_type: str
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        m = re.search(r"charset=([\w\-]+)", self.content_type, re.I)
        for enc in ([m.group(1)] if m else []) + ["utf-8"]:
            try:
                return self.body.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return self.body.decode("utf-8", errors="replace")


class SafeFetcher:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver = default_resolver,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.settings = settings
        self.resolver = resolver
        self.sleep, self.clock = sleep, clock
        self.client = httpx.Client(
            transport=transport,
            follow_redirects=False,
            timeout=httpx.Timeout(settings.scrape_timeout_seconds),
            headers={
                "User-Agent": settings.scrape_user_agent,
                "Accept-Language": "en,ta;q=0.8,hi;q=0.8",
            },
        )
        self._last: dict[str, float] = {}
        self._delay: dict[str, float] = {}

    def __enter__(self) -> "SafeFetcher":
        return self

    def __exit__(self, *exc) -> None:
        self.client.close()

    def set_delay(self, host: str, seconds: float) -> None:
        self._delay[host] = max(seconds, self.settings.scrape_delay_seconds)

    def _wait(self, host: str) -> None:
        gap = self._delay.get(host, self.settings.scrape_delay_seconds)
        last = self._last.get(host)
        if last is not None:
            remaining = gap - (self.clock() - last)
            if remaining > 0:
                self.sleep(remaining)
        self._last[host] = self.clock()

    def fetch(
        self,
        url: str,
        accept: tuple[str, ...] = ("text/html", "application/xhtml+xml"),
        max_bytes: int | None = None,
    ) -> FetchResult:
        s = self.settings
        limit = max_bytes or s.scrape_max_bytes
        started = self.clock()
        current = url
        for _hop in range(s.scrape_max_redirects + 1):
            try:
                validate_url(current, s, self.resolver)
            except UnsafeURL as e:
                raise FetchError(str(e)) from e
            self._wait(urlsplit(current).netloc.lower())
            try:
                with self.client.stream("GET", current) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location")
                        if not loc:
                            raise FetchError("Redirect without a Location header.")
                        current = urljoin(current, loc)
                        continue
                    ctype = resp.headers.get("content-type", "").lower()
                    if resp.status_code == 200 and not any(a in ctype for a in accept):
                        raise FetchError(f"Unsupported content type '{ctype or 'unknown'}'.")
                    declared = resp.headers.get("content-length", "")
                    if declared.isdigit() and int(declared) > limit:
                        raise FetchError("Page is larger than the size limit.")
                    body = bytearray()
                    for chunk in resp.iter_bytes():
                        body.extend(chunk)
                        if len(body) > limit:
                            raise FetchError("Page is larger than the size limit.")
                        if self.clock() - started > s.scrape_timeout_seconds * 3:
                            raise FetchError("The server answered too slowly.")
                    return FetchResult(
                        current, resp.status_code, ctype,
                        {k.lower(): v for k, v in resp.headers.items()}, bytes(body),
                    )  # fmt: skip
            except httpx.HTTPError as e:
                raise FetchError(f"{e.__class__.__name__} while fetching {current}") from e
        raise FetchError(f"Too many redirects (more than {s.scrape_max_redirects}).")


# --------------------------------------------------------------------------- crawling
@dataclass
class CrawledPage:
    url: str
    title: str
    text: str
    content_hash: str


@dataclass
class CrawlReport:
    fetched: int = 0
    indexed: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    skipped_samples: dict[str, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    gone: set[str] = field(default_factory=set)  # URLs that are 404/410/noindex/robots-blocked now

    def skip(self, reason: str, url: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1
        samples = self.skipped_samples.setdefault(reason, [])
        if len(samples) < 3:
            samples.append(url)

    def error(self, message: str) -> None:
        if len(self.errors) < 10:
            self.errors.append(message[:300])

    def to_dict(self) -> dict:
        return {
            "fetched": self.fetched,
            "indexed": self.indexed,
            "skipped": self.skipped,
            "skipped_samples": self.skipped_samples,
            "errors": self.errors,
        }


def _sitemap_urls(fetcher: SafeFetcher, url: str, domain: str, depth: int = 0) -> list[str]:
    try:
        res = fetcher.fetch(
            url, accept=("xml", "text/plain"), max_bytes=fetcher.settings.scrape_max_bytes
        )
        if res.status != 200:
            return []
        text = res.text
        if "<!doctype" in text.lower() or "<!entity" in text.lower():
            return []  # refuse XML tricks
        root = ET.fromstring(text)
    except (FetchError, ET.ParseError):
        return []
    locs = [(el.text or "").strip() for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "loc"]
    if root.tag.rsplit("}", 1)[-1] == "sitemapindex":
        out: list[str] = []
        if depth == 0:
            for child in locs[:3]:
                out += _sitemap_urls(fetcher, child, domain, depth + 1)
        return out
    return [u for u in locs if domain_of(u) == domain]


def crawl(
    start_url: str,
    fetcher: SafeFetcher,
    settings: Settings,
    max_pages: int,
    extra_seeds: list[str] | None = None,
) -> tuple[list[CrawledPage], CrawlReport]:
    """Breadth-first crawl of ONE site. Returns the indexable pages and a report."""
    report = CrawlReport()
    start = normalize_url(start_url)
    if start is None:
        report.error("The start URL is not valid.")
        return [], report
    max_pages = max(1, min(max_pages, settings.scrape_max_pages_cap))
    domain = domain_of(start)
    robots_cache: dict[str, Robots] = {}

    def robots_for(url: str) -> Robots:
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in robots_cache:
            robots_cache[origin] = _load_robots(fetcher, origin, settings, report)
            fetcher.set_delay(p.netloc.lower(), robots_cache[origin].delay)
        return robots_cache[origin]

    queue: deque[tuple[str, int]] = deque([(start, 0)])
    seen = {start}

    def enqueue(u: str | None, depth: int) -> None:
        if u and u not in seen and domain_of(u) == domain:
            seen.add(u)
            queue.append((u, depth))

    base_robots = robots_for(start)
    sitemap_locs = [u for u in base_robots.sitemaps if domain_of(u) == domain] or [
        urljoin(start, "/sitemap.xml")
    ]
    for sm in sitemap_locs[:3]:
        for loc in _sitemap_urls(fetcher, sm, domain)[: max_pages * 2]:
            enqueue(normalize_url(loc), 1)
    for u in extra_seeds or []:
        enqueue(normalize_url(u), 1)

    pages: list[CrawledPage] = []
    hashes: set[str] = set()
    attempts = 0
    while queue and len(pages) < max_pages and attempts < max_pages * 3:
        url, depth = queue.popleft()
        if not robots_for(url).allowed(url):
            report.skip("robots", url)
            report.gone.add(url)
            continue
        attempts += 1
        try:
            res = fetcher.fetch(url)
        except FetchError as e:
            report.error(f"{url}: {e}")
            report.skip("error", url)
            continue
        report.fetched += 1
        final = normalize_url(res.url)
        if final is None or domain_of(final) != domain:
            report.skip("offsite_redirect", url)
            continue
        if res.status in (404, 410):
            report.skip(f"http_{res.status}", url)
            report.gone.update({url, final})
            continue
        if res.status != 200:
            report.skip(f"http_{res.status}", url)
            continue
        if final != url:
            if final in seen and final not in (url,):
                report.skip("redirect_duplicate", url)
                continue
            seen.add(final)
        if not robots_for(final).allowed(final):
            report.skip("robots", final)
            report.gone.update({url, final})
            continue

        header_dirs = res.headers.get("x-robots-tag", "").lower()
        page = extract(res.text)
        if page.noindex or "noindex" in header_dirs:
            report.skip("noindex", final)
            report.gone.update({url, final})
        else:
            if len(page.text) < MIN_TEXT_CHARS:
                report.skip("empty", final)
            else:
                digest = hashlib.sha256(page.text.encode()).hexdigest()
                if digest in hashes:
                    report.skip("duplicate", final)
                else:
                    hashes.add(digest)
                    pages.append(CrawledPage(final, page.title, page.text, digest))
        if not (page.nofollow or "nofollow" in header_dirs) and depth < settings.scrape_max_depth:
            for href, _text in page.links:
                enqueue(normalize_url(href, base=final), depth + 1)

    report.indexed = len(pages)
    return pages, report


def _load_robots(fetcher: SafeFetcher, origin: str, settings: Settings, report: CrawlReport):
    try:
        res = fetcher.fetch(
            f"{origin}/robots.txt", accept=("text/plain", "text/", "application/octet"),
            max_bytes=500_000,
        )  # fmt: skip
    except FetchError as e:
        report.error(f"robots.txt unreachable ({e}); treating the site as not crawlable")
        return Robots(disallow_all=True)
    if 400 <= res.status < 500:
        return Robots()  # no robots.txt: everything allowed
    if res.status != 200:
        report.error(f"robots.txt returned {res.status}; treating the site as not crawlable")
        return Robots(disallow_all=True)
    return parse_robots(res.text, settings.scrape_user_agent)
