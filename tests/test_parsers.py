import io
import zipfile
from pathlib import Path

import pytest

from app.rag.parsers import ParseError, parse_file

FIXTURES = Path(__file__).parent / "fixtures"


def make_docx(
    paragraphs: list[tuple[str, str | None]], rows: list[list[str]] | None = None
) -> bytes:
    """Build a minimal .docx by hand. paragraphs = [(text, style_or_None)]."""
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = ""
    for text, style in paragraphs:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body += f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"
    if rows:
        body += "<w:tbl>"
        for row in rows:
            body += (
                "<w:tr>"
                + "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row)
                + "</w:tr>"
            )
        body += "</w:tbl>"
    xml = f'<?xml version="1.0"?><w:document {ns}><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_txt_utf8_and_cp1252():
    assert parse_file("a.txt", "Fees: ₹5,000".encode())[0].text == "Fees: ₹5,000"
    assert "café" in parse_file("a.txt", "café".encode("cp1252"))[0].text


def test_markdown_passthrough():
    pages = parse_file("a.md", b"# Title\n\nBody")
    assert pages[0].text.startswith("# Title")


def test_csv_rows_become_self_describing():
    data = b"Programme,Fee\nCSE,110000\nECE,95000\n"
    text = parse_file("fees.csv", data)[0].text
    assert "Programme: CSE | Fee: 110000" in text
    assert "Programme: ECE | Fee: 95000" in text


def test_docx_headings_paragraphs_and_tables():
    data = make_docx(
        [("Hostel Rules", "Heading1"), ("Carry your ID card.", None)],
        rows=[["Hostel", "In-time"], ["Boys", "9:30 PM"]],
    )
    text = parse_file("rules.docx", data)[0].text
    assert text.startswith("# Hostel Rules")
    assert "Carry your ID card." in text
    assert "Boys | 9:30 PM" in text


def test_pdf_fixture_has_page_numbers():
    pages = parse_file("brochure.pdf", (FIXTURES / "sample_brochure.pdf").read_bytes())
    assert [p.page for p in pages] == [1, 2]
    assert "How to apply" in pages[1].text


def test_pdf_signature_mismatch_rejected():
    with pytest.raises(ParseError, match="not a PDF"):
        parse_file("fake.pdf", b"hello world")


def test_corrupt_docx_rejected():
    with pytest.raises(ParseError, match="valid .docx"):
        parse_file("bad.docx", b"PK not really a zip")


def test_unsupported_extension_rejected():
    with pytest.raises(ParseError, match="Unsupported"):
        parse_file("malware.exe", b"MZ")


def test_empty_text_rejected():
    with pytest.raises(ParseError):
        parse_file("empty.txt", b"   \n  ")
