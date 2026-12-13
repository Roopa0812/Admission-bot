from datetime import date

import httpx
import pytest

from app.services import site_export
from app.services.crawler import CrawledPage
from app.services.site_export import (
    RecordingFetcher,
    build_files,
    export_site,
    group_for,
    strip_boilerplate,
)
from tests.web_helpers import fake_resolver, html, make_site, web_settings

TODAY = date(2026, 12, 10)
MENU = "<p>Apply Now Menu</p><p>Quick Links Home About</p>"
CONTACT = "<p>Email: admissions@demo.edu</p><p>Phone +91 91500 75661</p>"


def page(title, body):
    return html(title, f"<main><h1>{title}</h1>{body}<div>{MENU}{CONTACT}</div></main>")


def make_pages(extra=None):
    pages = {
        "/": page(
            "Demo University",
            "<p>Welcome to Demo University in Chennai, a liberal education university.</p>"
            '<a href="/admission">Admission</a><a href="/schools/law">Law</a>'
            '<a href="/team/dean">Dean</a><a href="/student-life">Life</a>'
            '<a href="/overview">About</a><a href="/blogs/news-1">Blog</a>'
            '<a href="/noindex">x</a><a href="/files/policy.pdf">Anti Ragging Policy</a>',
        ),
        "/admission": page(
            "Admission",
            "<p>Apply online. The application fee of INR 500 is payable by UPI.</p>"
            "<p>Results come out two to ten days after the interaction round.</p>",
        ),
        "/faq": page(
            "FAQ",
            "<p>How do I pay? The non-refundable application fee is Rs. 523 in this FAQ.</p>"
            "<p>Hostel to start in early 2023 near the campus on the main road.</p>",
        ),
        "/schools/law": page(
            "School of Law", "<p>The School of Law offers the BA LLB Honours five year course.</p>"
        ),
        "/team/dean": page(
            "Dr A Dean", "<p>Dr A Dean is the Dean of the School of Law and teaches regulation.</p>"
        ),
        "/student-life": page(
            "Student life", "<p>Students join clubs, sports teams and the placement cell.</p>"
        ),
        "/overview": page(
            "Overview", "<p>Demo University was founded in 2018 by an eminent industry leader.</p>"
        ),
        "/blogs/news-1": page(
            "A blog post", "<p>A long blog post about campus life and an open day event.</p>"
        ),
        "/noindex": html(
            "Hidden",
            "<p>This page must never be exported because it says noindex clearly.</p>",
            head='<meta name="robots" content="noindex">',
        ),
        "/files/policy.pdf": (200, "application/pdf", "%PDF-1.4 fake policy"),
        "/sitemap.xml": (
            200,
            "application/xml",
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(
                f"<url><loc>https://demo.edu{p}</loc></url>"
                for p in [
                    "/",
                    "/admission",
                    "/faq",
                    "/schools/law",
                    "/team/dean",
                    "/student-life",
                    "/overview",
                    "/blogs/news-1",
                    "/noindex",
                    "/gone",
                ]  # fmt: skip
            )
            + "</urlset>",
        ),
        **(extra or {}),
    }
    # Pad with extra pages so that the menu counts as repeated boilerplate (needs 8+ pages).
    return pages


def run(tmp_path, pages=None, robots=None, **kw):
    settings = web_settings(tmp_path)
    handler = make_site(pages or make_pages(), robots=robots)
    seen: list[str] = []
    fetcher = RecordingFetcher(
        settings,
        transport=httpx.MockTransport(handler),
        resolver=fake_resolver(),
        sleep=lambda s: None,
        progress=seen.append,
    )
    out = tmp_path / "export"
    with fetcher:
        res = export_site(fetcher, "https://demo.edu/", out, "Demo University", today=TODAY, **kw)
    return res, out, seen


# ---- grouping
@pytest.mark.parametrize(
    "url,group",
    [
        ("https://x.edu/", "about-research-policies"),
        ("https://x.edu/schools/school-of-law", "schools-programs"),
        ("https://x.edu/program/btech-data-science", "schools-programs"),
        ("https://x.edu/team/k.v.-ramani", "faculty-leadership"),
        ("https://x.edu/faculty", "faculty-leadership"),
        ("https://x.edu/sai-university-fees", "admissions"),
        ("https://x.edu/saiu-cat", "admissions"),
        ("https://x.edu/faq", "admissions"),
        ("https://x.edu/scholarships", "admissions"),
        ("https://x.edu/internship-and-placement-assistance", "student-life-placements"),
        ("https://x.edu/blogs/my-post", "news-blogs"),
        ("https://x.edu/saiu-events", "news-blogs"),
        ("https://x.edu/saiu-act", "about-research-policies"),
        ("https://x.edu/sai-university-contact", "about-research-policies"),
        ("https://x.edu/something-else", "other"),
    ],
)
def test_group_for(url, group):
    assert group_for(url) == group


# ---- boilerplate
def _cp(i, text):
    return CrawledPage(f"https://x.edu/p{i}", f"P{i}", text, str(i))


def test_boilerplate_removed_but_contact_kept_once():
    pages = [
        _cp(i, f"# P{i}\nApply Now Menu\nEmail: a@x.edu\nUnique fact number {i} about admissions.")
        for i in range(10)
    ]
    cleaned, sitewide = strip_boilerplate(pages)
    assert all("Apply Now Menu" not in p.text for p in cleaned)
    assert all("a@x.edu" not in p.text for p in cleaned)
    assert sitewide == ["Email: a@x.edu"]
    assert "Unique fact number 3 about admissions." in cleaned[3].text
    assert cleaned[3].text.startswith("# P3")


def test_boilerplate_untouched_for_small_sites():
    pages = [_cp(i, f"# P{i}\nApply Now Menu\nfact {i}") for i in range(3)]
    cleaned, sitewide = strip_boilerplate(pages)
    assert [p.text for p in cleaned] == [p.text for p in pages] and sitewide == []


# ---- files
def test_build_files_adds_source_line_and_splits_big_groups(monkeypatch):
    monkeypatch.setattr(site_export, "MAX_FILE_CHARS", 120)
    pages = [_cp(i, f"# Faq {i}\n" + "word " * 20) for i in range(4)]
    pages = [CrawledPage(f"https://x.edu/faq/{i}", p.title, p.text, p.content_hash)
             for i, p in enumerate(pages)]  # fmt: skip
    files = build_files(pages, [], "Demo", TODAY)
    assert sorted(files) == [f"01-admissions-part{i}.txt" for i in range(1, 5)]
    first = files["01-admissions-part1.txt"]
    assert "# Faq 0\nSource: https://x.edu/faq/0\n" in first
    assert first.startswith("Demo - Admissions")


# ---- the whole export
def test_export_end_to_end(tmp_path):
    res, out, seen = run(tmp_path)
    names = sorted(p.name for p in out.iterdir())
    assert "COVERAGE.md" in names and "pdfs" in names
    assert "01-admissions.txt" in names and "02-schools-programs.txt" in names
    assert "03-faculty-leadership.txt" in names and "99-news-blogs.txt" in names

    admissions = (out / "01-admissions.txt").read_text(encoding="utf-8")
    assert "Source: https://demo.edu/admission" in admissions
    assert "ten days after the interaction round" in admissions
    everything = "".join((out / n).read_text(encoding="utf-8") for n in names if n.endswith(".txt"))
    assert "Apply Now Menu" not in everything  # repeated menu removed
    assert "must never be exported" not in everything  # noindex page skipped
    sitewide = (out / "00-sitewide-contact.txt").read_text(encoding="utf-8")
    assert sitewide.count("admissions@demo.edu") == 1
    assert (out / "pdfs" / "anti-ragging-policy.pdf").read_bytes().startswith(b"%PDF")
    assert any("demo.edu" in line for line in seen)


def test_coverage_report_cross_check(tmp_path):
    res, out, _ = run(tmp_path)
    cov = (out / "COVERAGE.md").read_text(encoding="utf-8")
    assert "Pages listed in the site's sitemap: 10" in cov
    assert "https://demo.edu/gone - fetch result: 404" in cov  # listed but missing
    assert "https://demo.edu/noindex - fetched, but no readable text" in cov
    assert "https://demo.edu/faq" in cov and "early 2023" in cov  # stale year flagged
    assert "different amounts" in cov and "500:" in cov and "523:" in cov
    assert "Anti Ragging Policy" not in cov or "pdfs/anti-ragging-policy.pdf" in cov
    assert "anti-ragging-policy.pdf" in cov


def test_robots_blocks_everything(tmp_path):
    res, out, _ = run(tmp_path, robots="User-agent: *\nDisallow: /")
    assert res.blocked_by_robots and res.pages == []
    assert sorted(p.name for p in out.iterdir()) == ["COVERAGE.md"]
    assert "robots.txt does not allow crawling" in (out / "COVERAGE.md").read_text("utf-8")


def test_pdf_blocked_by_robots_is_reported_not_downloaded(tmp_path):
    res, out, _ = run(tmp_path, robots="User-agent: *\nDisallow: /files/")
    assert [p.status for p in res.pdfs] == ["blocked_by_robots"]
    assert not (out / "pdfs").exists()


def test_no_pdfs_option_and_old_files_are_removed(tmp_path):
    out = tmp_path / "export"
    out.mkdir()
    (out / "02-schools-programs-part9.txt").write_text("old", encoding="utf-8")
    (out / "notes.txt").write_text("mine", encoding="utf-8")
    res, out, _ = run(tmp_path, max_pdfs=0)
    assert not (out / "02-schools-programs-part9.txt").exists()
    assert (out / "notes.txt").read_text(encoding="utf-8") == "mine"  # user files stay
    assert res.pdfs == [] and not (out / "pdfs").exists()


def test_fake_pdf_is_not_saved(tmp_path):
    pages = make_pages({"/files/policy.pdf": (200, "application/pdf", "<html>not a pdf</html>")})
    res, out, _ = run(tmp_path, pages=pages)
    assert [p.status for p in res.pdfs] == ["not_a_pdf"]
    assert not list((out / "pdfs").glob("*.pdf")) if (out / "pdfs").exists() else True
