import pytest

from app.rag.chunking import chunk_pages
from app.rag.parsers import ParsedPage


def test_heading_path_is_attached():
    text = "# Fees\n\nIntro line.\n\n## B.Tech\n\nCSE costs 1,10,000.\n\n## M.Tech\n\nM.Tech costs 85,000."
    chunks = chunk_pages([ParsedPage(text)], size=1000, overlap=100)
    by_heading = {c.heading: c.content for c in chunks}
    assert "Fees > B.Tech" in by_heading
    assert "1,10,000" in by_heading["Fees > B.Tech"]
    assert "Fees > M.Tech" in by_heading
    assert "85,000" not in by_heading["Fees > B.Tech"]  # sections never bleed into each other


def test_embed_text_includes_heading():
    chunks = chunk_pages([ParsedPage("# Hostel\n\nTriple sharing costs 85,000.")])
    assert chunks[0].embed_text.startswith("Hostel\n")


def test_long_text_is_split_with_overlap():
    text = " ".join(f"Counselling slot number {i} is open on working days." for i in range(80))
    chunks = chunk_pages([ParsedPage(text)], size=500, overlap=100)
    assert len(chunks) > 5
    assert all(len(c.content) <= 500 + 100 + 2 for c in chunks)
    # overlap: the start of each chunk repeats the end of the previous one
    for prev, cur in zip(chunks, chunks[1:], strict=False):
        tail_words = prev.content.split()[-3:]
        assert " ".join(tail_words) in cur.content[:200]


def test_page_numbers_preserved():
    pages = [ParsedPage("First page text.", page=1), ParsedPage("Second page text.", page=2)]
    chunks = chunk_pages(pages)
    assert [c.page for c in chunks] == [1, 2]


def test_single_huge_word_run_still_splits():
    chunks = chunk_pages(
        [ParsedPage(" ".join(f"word{i}" for i in range(800)))], size=300, overlap=50
    )
    assert len(chunks) > 10
    assert all(len(c.content) <= 360 for c in chunks)


def test_empty_input_gives_no_chunks():
    assert chunk_pages([ParsedPage("   \n\n  ")]) == []


def test_overlap_must_be_smaller_than_size():
    with pytest.raises(ValueError):
        chunk_pages([ParsedPage("x")], size=100, overlap=100)
