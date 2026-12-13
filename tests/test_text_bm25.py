from app.rag.bm25 import Bm25Index
from app.rag.text import stem, terms, tokenize


def test_numbers_times_and_amounts_stay_whole():
    toks = tokenize("Fee is 1,10,000 at 8:30 PM, cut-off 193.5!")
    assert "1,10,000" in toks and "8:30" in toks and "193.5" in toks
    assert "pm" in toks and "cut" in toks


def test_hindi_and_tamil_words_are_not_split_at_vowel_signs():
    assert tokenize("शुल्क कितना है") == ["शुल्क", "कितना", "है"]
    assert tokenize("கட்டணம் எவ்வளவு") == ["கட்டணம்", "எவ்வளவு"]


def test_stemming_plurals():
    assert stem("certificates") == "certificate"
    assert stem("fees") == "fee"
    assert stem("categories") == "category"
    assert stem("class") == "class" and stem("status") == "status"
    assert stem("1,10,000") == "1,10,000"
    assert stem("शुल्क") == "शुल्क"


def test_stopwords_removed_but_all_stopword_query_still_searches():
    assert terms("What is the fee for the MBA?") == ["fee", "mba"]
    assert terms("what is the") == ["what", "is", "the"]


def test_bm25_prefers_rare_term_and_ignores_unmatched():
    docs = [
        terms(t)
        for t in [
            "hostel fee double sharing",
            "tuition fee cse merit",
            "tuition fee ece merit",
            "migration certificate for cbse students",
        ]
    ]
    idx = Bm25Index(docs)
    scores = idx.scores(terms("migration certificate"))
    assert list(scores) == [3]  # only the doc that contains the terms
    fee = idx.scores(terms("fee"))
    assert set(fee) == {0, 1, 2}
    assert idx.scores(terms("nonexistent")) == {}


def test_bm25_empty_corpus():
    assert Bm25Index([]).scores(["x"]) == {}


def test_bm25_shorter_doc_scores_higher_for_same_term_count():
    idx = Bm25Index([terms("refund policy"), terms("refund " + "filler word " * 40)])
    s = idx.scores(["refund"])
    assert s[0] > s[1]
