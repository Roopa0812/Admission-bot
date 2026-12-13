from app.rag.chunking import chunk_pages
from app.rag.htmltext import extract
from app.rag.parsers import ParsedPage

DOC = """<html><head><title>Fees | Demo</title>
<meta name="robots" content="noindex, nofollow"><meta name="Description" content="d"></head>
<body><nav><a href="/menu">Menu item</a> NAVTEXT</nav>
<h1>Fee Structure</h1><p>Tuition is <b>1,20,000</b> per year.</p>
<h2>Hostel</h2><ul><li>Single room 1,50,000</li><li>Double room 1,05,000</li></ul>
<table><tr><th>Course</th><th>Seats</th></tr><tr><td>CSE</td><td>120</td></tr></table>
<script>var x = "SCRIPTTEXT";</script><style>.a{}</style>
<aside>ASIDETEXT</aside><form><input>FORMTEXT</form>
<footer>FOOTERTEXT <a href="/about">About</a></footer></body></html>"""


def test_extracts_markdownish_text_and_drops_chrome():
    p = extract(DOC)
    assert p.title == "Fees | Demo"
    assert p.text.startswith("# Fees | Demo\n\n## Fee Structure")
    assert "Tuition is 1,20,000 per year." in p.text
    assert "### Hostel\n\n- Single room 1,50,000\n- Double room 1,05,000" in p.text
    assert "Course | Seats\nCSE | 120" in p.text
    for junk in ("NAVTEXT", "SCRIPTTEXT", "ASIDETEXT", "FORMTEXT", "FOOTERTEXT", "Menu item"):
        assert junk not in p.text


def test_links_collected_even_from_nav_and_footer():
    hrefs = [h for h, _ in extract(DOC).links]
    assert hrefs == ["/menu", "/about"]


def test_meta_robots_and_names():
    p = extract(DOC)
    assert p.noindex and p.nofollow
    assert p.meta["description"] == "d"
    assert not extract("<html><body><p>hi</p></body></html>").noindex


def test_unclosed_form_does_not_swallow_page_after_body():
    p = extract("<html><body><form><p>x</p></body></html>")
    assert p.text == ""  # nothing leaks, and no crash


def test_output_feeds_chunker_with_headings():
    chunks = chunk_pages([ParsedPage(extract(DOC).text)])
    assert any("Fee Structure" in (c.heading or "") for c in chunks)
    assert any("Hostel" in (c.heading or "") for c in chunks)


def test_broken_markup_does_not_raise():
    assert extract("<div><p>unclosed <b>bold <a href='x'>link").text.startswith("unclosed")
