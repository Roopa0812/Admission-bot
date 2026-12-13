"""Fix 4: a short standalone question is searched alone, and a citation the model forgot is taken
from the passage the answer really came from (not blindly from passage #1)."""

import uuid

import pytest

from app.core.config import Settings
from app.db.models import Tenant
from app.rag.retriever import Hit
from app.services.answering import (
    Prepared,
    _best_passage,
    _citations,
    followup_query,
    generate_answer,
)
from tests.conftest import FakeLLM

HOSTEL_TURN = [
    {"role": "user", "content": "How much is the single AC room?"},
    {"role": "assistant", "content": "The hostel fee for a single room with AC is ₹1,30,000. [1]"},
]


@pytest.mark.parametrize(
    "question",
    ["how do i apply", "How do I apply?", "scholarship?", "hostel?", "fees?", "how are you"],
)
def test_short_standalone_question_is_searched_alone(question):
    assert followup_query(question, HOSTEL_TURN) == question


@pytest.mark.parametrize(
    "question",
    [
        "and for ECE?",
        "And for ECE",
        "what about hostel",
        "how about NRI",
        "for civil",
        "also scholarships",
        "ECE?",
        "NRI?",
        "single",
        "और ECE",
    ],
)
def test_fragment_is_searched_with_the_previous_question(question):
    assert followup_query(question, HOSTEL_TURN) == f"How much is the single AC room? {question}"


def test_long_question_is_never_merged_even_with_a_cue_word():
    q = "and what is the hostel fee for a double room?"
    assert followup_query(q, HOSTEL_TURN) == q


def test_no_history_means_no_merge():
    assert followup_query("and for ECE?", []) == "and for ECE?"
    assert followup_query("ECE?", None) == "ECE?"


# ------------------------------------------------------------------ citation fallback
def hit(source, heading, content, score=0.6):
    return Hit(uuid.uuid4(), uuid.uuid4(), source, None, heading, content, score)


SCHOLARSHIP = hit(
    "04_scholarships.md",
    "Scholarships > How to apply",
    "Fill the scholarship form at the admissions office and submit it with supporting "
    "documents by 30 June 2027. Late applications are not considered.",
)
FAQ = hit(
    "08_faq.md",
    "FAQ > Can I apply for more than one programme?",
    "Yes. One application form lets you choose up to 3 programmes in order of preference.",
)
BROCHURE = hit(
    "admission_brochure.pdf",
    None,
    "How to apply\n1. Register on the admissions portal with your email and mobile number.\n"
    "2. Fill the application form and choose up to 3 programmes in order of preference.\n"
    "3. Pay the application fee online.\n4. Appear for the DCE Entrance Test on 16 May 2027.\n"
    "5. Attend counselling and original document verification.\n"
    "6. Pay the fees within 7 days of seat allotment to confirm your admission.",
)
HOSTEL = hit(
    "05_hostel_and_facilities.md",
    "Hostel > Room fees",
    "A single room with AC costs 1,30,000 per year including mess.",
)
STEPS_ANSWER = (
    "Here is how to apply:\nRegister on the admissions portal with your email and mobile number.\n"
    "Fill the application form and choose up to 3 programmes.\nPay the application fee online.\n"
    "Appear for the DCE Entrance Test.\nAttend counselling and original document verification.\n"
    "Pay the fees within 7 days of seat allotment."
)


def test_forgotten_citation_uses_the_passage_the_answer_came_from():
    hits = [HOSTEL, SCHOLARSHIP, FAQ, BROCHURE]  # the hostel passage is ranked first
    citations = _citations(STEPS_ANSWER, hits)
    assert [c.source_name for c in citations] == ["admission_brochure.pdf"]
    assert citations[0].n == 4


def test_forgotten_citation_with_no_overlap_falls_back_to_passage_one():
    assert _best_passage("zzz qqq", [HOSTEL, BROCHURE]) == 1
    assert [c.n for c in _citations("zzz qqq", [HOSTEL, BROCHURE])] == [1]


def test_tie_goes_to_the_earlier_passage():
    a = hit("a.md", None, "apply online")
    b = hit("b.md", None, "apply online")
    assert _best_passage("apply online", [a, b]) == 1


def test_explicit_citation_marks_are_still_respected():
    assert [
        c.n
        for c in _citations(
            "Pay online [4]. Late is not allowed [2].", [HOSTEL, SCHOLARSHIP, FAQ, BROCHURE]
        )
    ] == [4, 2]


def test_out_of_range_citation_mark_falls_back_to_the_best_passage():
    # [9] points at no passage, so it is ignored and the overlap rule decides
    answer = "A single room with AC costs 1,30,000 per year [9]"
    assert [c.n for c in _citations(answer, [BROCHURE, HOSTEL])] == [2]


def test_answer_without_marks_cites_the_right_source_end_to_end():
    tenant = Tenant(slug="x", name="X College", site_key="k", settings={})
    p = Prepared(
        "how do i apply", "how do i apply", [HOSTEL, SCHOLARSHIP, FAQ, BROCHURE], 0.6, 1.0, False
    )
    answer = generate_answer(FakeLLM(reply=STEPS_ANSWER), Settings(), tenant, p)
    assert [c.source_name for c in answer.citations] == ["admission_brochure.pdf"]
