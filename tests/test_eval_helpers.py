from app.rag.retriever import Hit
from scripts.eval_retrieval import check_answer, first_hit_rank, is_refused, load_questions


def hit(text, heading=None):
    return Hit(None, None, "f.md", None, heading, text, 0.5)


def test_first_hit_rank():
    hits = [hit("nothing here"), hit("The Migration Certificate is needed"), hit("x")]
    assert first_hit_rank(hits, ["migration certificate"]) == 2
    assert first_hit_rank(hits, ["absent"]) is None
    assert first_hit_rank([hit("x", heading="Refund policy")], ["refund"]) == 1


def test_check_answer_rules():
    q = {"answerable": True, "expect_answer_all": ["1,05,000"], "expect_answer_any": []}
    assert check_answer(q, "It costs 1,05,000 per year", False)[0]
    assert not check_answer(q, "It costs a lot", False)[0]
    assert not check_answer(q, "I couldn't find that", True)[0]
    un = {"answerable": False, "expect_answer_all": [], "expect_answer_any": []}
    assert check_answer(un, "I couldn't find that", True)[0]
    assert not check_answer(un, "The package is 12 LPA", False)[0]
    anyq = {"answerable": True, "expect_answer_all": [], "expect_answer_any": ["cbse", "board"]}
    assert check_answer(anyq, "Only for CBSE students", False)[0]
    assert not check_answer(anyq, "Yes you do", False)[0]


def test_is_refused():
    assert is_refused(("q", 0.30, 0.2), 0.40, 0.6)
    assert not is_refused(("q", 0.30, 0.9), 0.40, 0.6)  # strong keyword match saves it
    assert not is_refused(("q", 0.55, 0.0), 0.40, 0.6)


def test_question_file_is_well_formed():
    qs = load_questions()
    assert len(qs) >= 30
    ids = [q["id"] for q in qs]
    assert len(ids) == len(set(ids))
    assert any(not q["answerable"] for q in qs) and any(q["answerable"] for q in qs)
    for q in qs:
        if q["answerable"]:
            assert q["expect_text"], q["id"]
