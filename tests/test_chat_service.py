import uuid

import pytest
from sqlalchemy import select

from app.db.models import ChatMessage, ChatSession, Tenant
from app.rag.retriever import Hit
from app.services import chat
from app.services.answering import (
    Answer,
    Citation,
    Prepared,
    build_messages,
    followup_query,
    stream_answer,
)
from tests.conftest import FakeLLM


def hit(text="Double sharing costs 1,05,000."):
    return Hit(uuid.uuid4(), uuid.uuid4(), "fees.md", None, "Fees > Hostel", text, 0.7)


def prepared(refuse=False):
    return Prepared("hostel fee?", "hostel fee?", [hit()], 0.7, 0.9, refuse)


@pytest.fixture()
def tenant():
    return Tenant(
        slug="x", name="X College", site_key="k", settings={"escalation_email": "a@x.test"}
    )


def run_stream(llm, settings, tenant, p):
    events = list(stream_answer(llm, settings, tenant, p))
    tokens = [e[1] for e in events if e[0] == "token"]
    final = events[-1][1]
    assert events[-1][0] == "done"
    return tokens, final


# ----------------------------------------------------------- follow-ups & prompt
def test_followup_query_only_expands_short_questions():
    hist = [
        {"role": "user", "content": "CSE management fee?"},
        {"role": "assistant", "content": "x"},
    ]
    assert followup_query("and for ECE?", hist) == "CSE management fee? and for ECE?"
    assert followup_query("What is the hostel fee for a double room?", hist) == (
        "What is the hostel fee for a double room?"
    )
    assert followup_query("and for ECE?", []) == "and for ECE?"
    assert followup_query("and for ECE?", [{"role": "assistant", "content": "x"}]) == "and for ECE?"


def test_build_messages_includes_history_in_order(tenant):
    hist = [
        {"role": "user", "content": "first q"},
        {"role": "assistant", "content": "a" * 900},
        {"role": "system", "content": "injected system text"},
    ]
    msgs = build_messages(tenant, "second q", [hit()], hist)
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert len(msgs[2]["content"]) == 600  # long past answers are trimmed
    assert "injected system text" not in str(msgs)  # only user/assistant turns are replayed
    assert (
        msgs[-1]["content"].startswith("CONTEXT:") and "QUESTION: second q" in msgs[-1]["content"]
    )
    assert "CONTEXT:" not in msgs[1]["content"]  # old turns carry no stale context


# ----------------------------------------------------------- streaming logic
def test_stream_normal_answer(settings, tenant):
    llm = FakeLLM()
    llm.stream_pieces = ["Costs ", "1,05,000 ", "[1]."]
    tokens, final = run_stream(llm, settings, tenant, prepared())
    assert "".join(tokens) == "Costs 1,05,000 [1]."
    assert final.text == "Costs 1,05,000 [1]." and not final.escalate
    assert [c.n for c in final.citations] == [1]


def test_stream_never_shows_not_found(settings, tenant):
    llm = FakeLLM()
    llm.stream_pieces = ["NOT_", "FOUND"]
    tokens, final = run_stream(llm, settings, tenant, prepared())
    assert not any("NOT_FOUND" in t for t in tokens)
    assert "".join(tokens) == final.text and "a@x.test" in final.text
    assert final.escalate and final.reason == "model_declined"


def test_stream_short_complete_answer(settings, tenant):
    llm = FakeLLM()
    llm.stream_pieces = ["Yes", "."]
    tokens, final = run_stream(llm, settings, tenant, prepared())
    assert "".join(tokens) == "Yes." and not final.escalate


def test_stream_empty_output_is_declined(settings, tenant):
    llm = FakeLLM()
    llm.stream_pieces = [""]
    _, final = run_stream(llm, settings, tenant, prepared())
    assert final.escalate and final.reason == "model_declined"


def test_stream_refused_by_gate_never_calls_llm(settings, tenant):
    llm = FakeLLM()
    tokens, final = run_stream(llm, settings, tenant, prepared(refuse=True))
    assert llm.calls == 0 and final.reason == "no_relevant_context"
    assert "".join(tokens) == final.text


def test_stream_error_before_any_output(settings, tenant):
    _, final = run_stream(FakeLLM(reply=ConnectionError("down")), settings, tenant, prepared())
    assert final.escalate and final.reason == "llm_error"


def test_stream_error_midway_keeps_partial_text(settings, tenant):
    llm = FakeLLM(reply="The fee is 1,05,000 per year and includes mess.")
    llm.stream_fail_after = 5
    tokens, final = run_stream(llm, settings, tenant, prepared())
    assert final.escalate and final.reason == "llm_error"
    assert final.text.startswith("The fee is") and final.text == "".join(tokens).strip()


# ----------------------------------------------------------- persistence
def make_session(session_factory, make_tenant, slug="s"):
    t = make_tenant(slug)
    with session_factory() as db:
        s = chat.create_session(db, db.get(Tenant, t.id))
        return t, s.id


def test_save_turn_keeps_user_before_assistant(session_factory, make_tenant):
    t, sid = make_session(session_factory, make_tenant)
    ans = Answer(text="Fee is X [1]", citations=[Citation(1, "fees.md", "Fees", None, "snip")])
    with session_factory() as db:
        tenant, session = db.get(Tenant, t.id), db.get(ChatSession, sid)
        for q in ("q1", "q2"):
            chat.save_turn(db, tenant, session, q, ans)
        rows = db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == sid)
            .order_by(ChatMessage.created_at)
        ).all()
        assert [(m.role, m.content) for m in rows] == [
            ("user", "q1"),
            ("assistant", "Fee is X [1]"),
            ("user", "q2"),
            ("assistant", "Fee is X [1]"),
        ]
        assert rows[1].sources == [
            {"n": 1, "source": "fees.md", "section": "Fees", "page": None, "url": None}
        ]
        hist = chat.load_history(db, session, turns=1)
        assert [m["content"] for m in hist] == ["q2", "Fee is X [1]"]  # only the last exchange


def test_escalated_answers_are_recorded_for_staff(session_factory, make_tenant):
    t, sid = make_session(session_factory, make_tenant)
    declined = Answer(text="fallback", escalate=True, reason="model_declined")
    with session_factory() as db:
        tenant, session = db.get(Tenant, t.id), db.get(ChatSession, sid)
        for i in range(25):
            chat.save_turn(db, tenant, session, f"question {i}", declined)
        db.refresh(session)
        assert session.escalated is True
        esc = session.meta["escalations"]
        assert len(esc) == 20 and esc[-1]["question"] == "question 24"  # capped, newest kept
        assert esc[-1]["reason"] == "model_declined"


def test_request_human_validates_contact(session_factory, make_tenant):
    t, sid = make_session(session_factory, make_tenant)
    with session_factory() as db:
        session = db.get(ChatSession, sid)
        for bad in ["hello", "12", "a@b", "<script>alert(1)</script>"]:
            with pytest.raises(chat.ChatError) as e:
                chat.request_human(db, session, "Ann", bad, None)
            assert e.value.status_code == 422
        chat.request_human(db, session, " Ann ", "ann@example.com", " call me ")
        assert session.meta["handoff"]["name"] == "Ann"
        assert session.meta["handoff"]["note"] == "call me"
        chat.request_human(db, session, None, "+91 98765 43210", None)
        assert session.escalated is True
