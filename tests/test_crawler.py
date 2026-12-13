import httpx
import pytest

from app.services.crawler import (
    FetchError,
    UnsafeURL,
    crawl,
    domain_of,
    normalize_url,
    parse_robots,
    validate_url,
)
from tests.web_helpers import fake_resolver, fetcher_for, html, make_site, web_settings

UA = "AdmissionBotCrawler/1.0 (+x)"


# ---- URL normalisation
def test_normalize_strips_fragment_tracking_and_default_port():
    assert (
        normalize_url("HTTPS://Demo.edu:443/a?utm_source=x&b=2&a=1#top")
        == "https://demo.edu/a?a=1&b=2"
    )
    assert normalize_url("/x", base="https://demo.edu/dir/") == "https://demo.edu/x"
    assert normalize_url("https://demo.edu") == "https://demo.edu/"


@pytest.mark.parametrize(
    "bad",
    ["mailto:a@b.com", "javascript:alert(1)", "ftp://x.com/a", "https://x.com/f.pdf",
     "https://x.com/i.PNG", "https://user:pw@x.com/", "https://x.com/" + "a" * 2100],
)  # fmt: skip
def test_normalize_rejects(bad):
    assert normalize_url(bad) is None


def test_domain_of_ignores_www_and_default_ports():
    assert domain_of("https://www.Demo.edu:443/x") == "demo.edu"
    assert domain_of("http://localhost:9000/") == "localhost:9000"
    assert domain_of("demo.edu") == "demo.edu"


# ---- SSRF guard
@pytest.mark.parametrize(
    "url",
    ["http://localhost/", "http://127.0.0.1/", "http://10.0.0.5/", "http://192.168.1.1/",
     "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
     "http://internal.test/", "http://2130706433/", "http://example.com:8080/",
     "file:///etc/passwd", "gopher://x/", "http://user:pw@example.com/"],
)  # fmt: skip
def test_ssrf_blocks_unsafe_urls(tmp_path, url):
    with pytest.raises(UnsafeURL):
        validate_url(url, web_settings(tmp_path), fake_resolver({"2130706433": ["127.0.0.1"]}))


def test_ssrf_allows_public_and_private_only_when_enabled(tmp_path):
    validate_url("https://example.com/", web_settings(tmp_path), fake_resolver())
    validate_url(
        "http://localhost:9000/",
        web_settings(tmp_path, scrape_allow_private_hosts=True),
        fake_resolver(),
    )


def test_redirect_to_private_address_is_blocked(tmp_path):
    def handler(req):
        return httpx.Response(302, headers={"location": "http://internal.test/admin"})

    f = fetcher_for(web_settings(tmp_path), handler)
    with pytest.raises(FetchError, match="private"):
        f.fetch("https://example.com/")


def test_too_many_redirects_and_size_limit_and_content_type(tmp_path):
    s = web_settings(tmp_path, scrape_max_redirects=2, scrape_max_bytes=100)
    loop = fetcher_for(s, lambda r: httpx.Response(302, headers={"location": "/again"}))
    with pytest.raises(FetchError, match="redirects"):
        loop.fetch("https://example.com/")
    big = fetcher_for(
        s, lambda r: httpx.Response(200, text="x" * 500, headers={"content-type": "text/html"})
    )
    with pytest.raises(FetchError, match="size"):
        big.fetch("https://example.com/")
    img = fetcher_for(
        s, lambda r: httpx.Response(200, content=b"x", headers={"content-type": "image/png"})
    )
    with pytest.raises(FetchError, match="content type"):
        img.fetch("https://example.com/")


def test_politeness_delay_between_requests_to_same_host(tmp_path):
    sleeps = []
    s = web_settings(tmp_path, scrape_delay_seconds=1.5)
    f = fetcher_for(s, make_site({"/a": html("A", "x"), "/b": html("B", "y")}))
    f.sleep = sleeps.append
    ticks = iter(range(0, 1000))
    f.clock = lambda: next(ticks) * 0.1
    f.fetch("https://example.com/a")
    f.fetch("https://example.com/b")
    assert sleeps and 1.0 < sleeps[0] <= 1.5


# ---- robots.txt
def test_robots_rules_longest_match_and_wildcards():
    r = parse_robots(
        "User-agent: *\nDisallow: /private/\nAllow: /private/public\nDisallow: /*.json$\n"
        "Crawl-delay: 99\nSitemap: https://x.com/s.xml\n",
        UA,
    )
    assert not r.allowed("https://x.com/private/a")
    assert r.allowed("https://x.com/private/public/page")
    assert not r.allowed("https://x.com/data.json")
    assert r.allowed("https://x.com/data.jsonx")
    assert r.delay == 10.0  # capped
    assert r.sitemaps == ["https://x.com/s.xml"]


def test_robots_specific_agent_group_wins_over_star():
    txt = "User-agent: *\nDisallow: /\n\nUser-agent: AdmissionBotCrawler\nDisallow: /secret\n"
    r = parse_robots(txt, UA)
    assert r.allowed("https://x.com/page") and not r.allowed("https://x.com/secret")


def test_robots_empty_disallow_allows_everything():
    assert parse_robots("User-agent: *\nDisallow:\n", UA).allowed("https://x.com/anything")


# ---- crawling a mock site
SITE = {
    "/": html("Home", "<h1>Welcome</h1><p>Welcome to the demo college admissions portal page.</p>"
              '<a href="/a">A</a><a href="/private/x">P</a><a href="/draft">D</a>'
              '<a href="https://other.org/">off</a><a href="/a#frag">dup</a>'),
    "/a": html("Page A", "<h1>A</h1><p>Page A has enough text to be indexed by the crawler.</p>"
               '<a href="/deep1">more</a>'),
    "/deep1": html("Deep 1", "<h1>D1</h1><p>Deep page one has plenty of text content here.</p>"
                   '<a href="/deep2">more</a>'),
    "/deep2": html("Deep 2", "<h1>D2</h1><p>Deep page two has plenty of text content here.</p>"),
    "/private/x": html("Private", "<p>SECRET-PRIVATE text that must never appear anywhere.</p>"),
    "/draft": html("Draft", "<p>DRAFT-NOINDEX text that must never appear anywhere here.</p>",
                   '<meta name="robots" content="noindex">'),
}  # fmt: skip


def run(tmp_path, pages=SITE, robots="User-agent: *\nDisallow: /private/\n", **kw):
    s = web_settings(tmp_path, **kw)
    return crawl("https://example.com/", fetcher_for(s, make_site(pages, robots)), s, 30)


def test_crawl_respects_robots_noindex_offsite_and_dedups(tmp_path):
    pages, rep = run(tmp_path)
    urls = {p.url for p in pages}
    assert "https://example.com/a" in urls
    assert not any("private" in u or "draft" in u or "other.org" in u for u in urls)
    assert all("SECRET" not in p.text and "DRAFT" not in p.text for p in pages)
    assert rep.skipped["robots"] == 1 and rep.skipped["noindex"] == 1
    assert "https://example.com/draft" in rep.gone


def test_crawl_depth_limit(tmp_path):
    pages, _ = run(tmp_path, scrape_max_depth=2)
    urls = {p.url for p in pages}
    assert "https://example.com/deep1" in urls and "https://example.com/deep2" not in urls


def test_crawl_max_pages(tmp_path):
    s = web_settings(tmp_path)
    pages, _ = crawl("https://example.com/", fetcher_for(s, make_site(SITE, "")), s, 2)
    assert len(pages) == 2


def test_robots_4xx_allows_5xx_blocks_everything(tmp_path):
    pages, _ = run(tmp_path, robots=None)  # 404 robots.txt
    assert any("private" in p.url for p in pages)
    s = web_settings(tmp_path)

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(503)
        return make_site(SITE)(req)

    pages, rep = crawl("https://example.com/", fetcher_for(s, handler), s, 10)
    assert pages == [] and any("robots.txt" in e for e in rep.errors)


def test_sitemap_seeds_unlinked_pages_and_foreign_urls_ignored(tmp_path):
    pages_map = {**SITE, "/hidden": html("Hidden", "<p>A page only the sitemap knows about it.</p>"),
                 "/sitemap.xml": (200, "application/xml",
                  '<urlset><url><loc>https://example.com/hidden</loc></url>'
                  '<url><loc>https://evil.org/x</loc></url></urlset>')}  # fmt: skip
    pages, _ = run(tmp_path, pages=pages_map)
    assert "https://example.com/hidden" in {p.url for p in pages}


def test_doctype_in_sitemap_is_refused(tmp_path):
    bad = (
        200,
        "application/xml",
        '<!DOCTYPE x [<!ENTITY a "b">]><urlset><url><loc>https://example.com/hidden</loc></url></urlset>',
    )
    pages, _ = run(tmp_path, pages={**SITE, "/sitemap.xml": bad,
                                    "/hidden": html("H", "<p>Hidden page body text long enough to count.</p>")})  # fmt: skip
    assert "https://example.com/hidden" not in {p.url for p in pages}


def test_offsite_redirect_skipped_and_x_robots_tag_noindex(tmp_path):
    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.path == "/":
            return httpx.Response(
                200,
                text=html(
                    "H",
                    '<p>Home page text that is long enough for indexing.</p><a href="/go">g</a><a href="/hdr">h</a>',
                ),
                headers={"content-type": "text/html"},
            )
        if req.url.path == "/go":
            return httpx.Response(302, headers={"location": "https://other.org/"})
        if req.url.path == "/hdr":
            return httpx.Response(
                200,
                text=html("X", "<p>Header noindex page with enough text content.</p>"),
                headers={"content-type": "text/html", "x-robots-tag": "noindex"},
            )
        return httpx.Response(404)

    s = web_settings(tmp_path)
    pages, rep = crawl("https://example.com/", fetcher_for(s, handler), s, 10)
    assert [p.url for p in pages] == ["https://example.com/"]
    assert rep.skipped.get("offsite_redirect") == 1 and rep.skipped.get("noindex") == 1
