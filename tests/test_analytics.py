"""Phase 10 analytics: topic rules and GET /api/v1/admin/<tenant>/analytics (SQLite, no model)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.db.models import ChatMessage, ChatSession
from app.services.analytics import source_kind
from app.services.tool_answers import SOURCE_NAME
from app.services.topics import LABELS, TOPICS, topic_of

ADMIN = {"X-Admin-Key": "test-admin-key"}
DOC = [{"n": 1, "source": "fees.pdf", "section": None, "page": 1, "url": None}]
DB = [{"n": 1, "source": SOURCE_NAME, "section": "Tuition", "page": None, "url": None}]


# ------------------------------------------------------------------ topic rules
@pytest.mark.parametrize(
    ("question", "topic"),
    [
        ("What is the B.Tech CS fee?", "fees"),
        ("application fee kitni hai, how much is the application fee", "fees"),
        ("Is there a scholarship if I score 96%?", "scholarships"),
        ("scholarship on the tuition fee", "scholarships"),
        ("Can I get an education loan?", "scholarships"),
        ("What is the hostel fee?", "hostel"),
        ("Is accommodation available for girls?", "hostel"),
        ("What is the last date to apply?", "dates"),
        ("When does counselling start?", "dates"),
        ("What is the minimum age to apply?", "eligibility"),
        ("Am I eligible with 60% in 12th?", "eligibility"),
        ("How do I apply?", "how_to_apply"),
        ("Which documents are required for registration?", "how_to_apply"),
        ("What is the average placement package?", "placements"),
        ("Do you offer internships?", "placements"),
        ("Which courses are offered in the school of law?", "programmes"),
        ("How many seats are there in B.Tech?", "programmes"),
        ("फीस कितनी है?", "fees"),
        ("छात्रवृत्ति कैसे मिलेगी?", "scholarships"),
        ("हॉस्टल की सुविधा है?", "hostel"),
        ("अंतिम तारीख क्या है?", "dates"),
        ("आवेदन कैसे करें?", "how_to_apply"),
        ("पात्रता क्या है?", "eligibility"),
        ("प्लेसमेंट कैसा है?", "placements"),
        ("कितनी सीटें हैं?", "programmes"),
        ("Who is the Dean of Law?", "other"),
        ("hello", "other"),
        ("", "other"),
    ],
)
def test_topic_rules(question, topic):
    assert topic_of(question) == topic


def test_every_topic_has_a_label_and_other_is_last():
    assert [k for k, _ in TOPICS][-1] == "other"
    assert set(LABELS) == {k for k, _ in TOPICS} and len(LABELS) == 9


def test_source_kind_from_saved_citations():
    assert source_kind(DB) == "database"
    assert source_kind(DOC) == "documents"
    assert source_kind(DOC + DB) == "database"
    assert source_kind([]) == "not_answered" and source_kind(None) == "not_answered"


# ------------------------------------------------------------------ endpoint
def add_turn(
    session_factory,
    tenant,
    question,
    sources,
    *,
    age_days=0.0,
    reason=None,
    session=None,
):
    """Store one question + answer the way chat.save_turn does; returns the session id."""
    asked = datetime.now(UTC) - timedelta(days=age_days)
    with session_factory() as db:
        if session is None:
            s = ChatSession(tenant_id=tenant.id, language="en", meta={})
            db.add(s)
            db.flush()
        else:
            s = db.get(ChatSession, session)
        db.add(
            ChatMessage(
                tenant_id=tenant.id, session_id=s.id, role="user", content=question, created_at=asked
            )
        )
        db.add(
            ChatMessage(
                tenant_id=tenant.id,
                session_id=s.id,
                role="assistant",
                content="answer",
                sources=sources,
                created_at=asked + timedelta(milliseconds=1),
            )
        )
        if reason:
            meta = dict(s.meta or {})
            meta["escalations"] = [
                *meta.get("escalations", []),
                {"question": question, "reason": reason, "at": asked.isoformat()},
            ]
            s.meta = meta
            s.escalated = True
        db.commit()
        return s.id


def get(client, slug="demo", days=None, headers=ADMIN):
    url = f"/api/v1/admin/{slug}/analytics" + (f"?days={days}" if days is not None else "")
    return client.get(url, headers=headers)


def topic_counts(body):
    return {t["topic"]: t["count"] for t in body["by_topic"]}


def test_empty_tenant_returns_zeros_for_every_topic(client, make_tenant):
    make_tenant("demo")
    body = get(client).json()
    assert body["days"] == 30 and body["total_questions"] == 0
    assert body["by_source"] == {"database": 0, "documents": 0, "not_answered": 0}
    assert body["unanswered_by_reason"] == []
    assert [t["topic"] for t in body["by_topic"]] == [k for k, _ in TOPICS]
    assert set(topic_counts(body).values()) == {0}
    assert body["truncated"] is False


def test_counts_topics_sources_and_reasons(client, make_tenant, session_factory):
    t = make_tenant("demo")
    add_turn(session_factory, t, "What is the B.Tech CS fee?", DB)
    add_turn(session_factory, t, "What is the application fee?", DOC)
    add_turn(session_factory, t, "How do I apply?", DOC)
    add_turn(session_factory, t, "Dean of Law?", [], reason="no_relevant_context")
    add_turn(session_factory, t, "Average placement package?", [], reason="model_declined")
    add_turn(session_factory, t, "I want to talk to someone", [], reason="user_requested_human")
    add_turn(session_factory, t, "Who is the registrar?", [])  # declined, reason not recorded
    body = get(client).json()
    assert body["total_questions"] == 7
    assert body["by_source"] == {"database": 1, "documents": 2, "not_answered": 4}
    counts = topic_counts(body)
    assert counts["fees"] == 2 and counts["how_to_apply"] == 1  # application fee = fees
    assert counts["placements"] == 1 and counts["other"] == 3
    assert sum(counts.values()) == 7
    reasons = {r["reason"]: r["count"] for r in body["unanswered_by_reason"]}
    assert reasons == {
        "no_relevant_context": 1,
        "model_declined": 1,
        "user_requested_human": 1,
        "unknown": 1,
    }
    assert sum(reasons.values()) == body["by_source"]["not_answered"]


def test_several_questions_in_one_chat_keep_their_own_reason(client, make_tenant, session_factory):
    t = make_tenant("demo")
    sid = add_turn(session_factory, t, "First unknown thing", [], age_days=0.2, reason="llm_error")
    add_turn(session_factory, t, "How do I apply?", DOC, age_days=0.1, session=sid)
    add_turn(session_factory, t, "Second unknown thing", [], age_days=0.0, reason="model_declined",
             session=sid)
    body = get(client).json()
    assert body["total_questions"] == 3
    reasons = {r["reason"]: r["count"] for r in body["unanswered_by_reason"]}
    assert reasons == {"llm_error": 1, "model_declined": 1}


def test_days_window_only_counts_recent_questions(client, make_tenant, session_factory):
    t = make_tenant("demo")
    add_turn(session_factory, t, "fee today", DOC, age_days=0.0)
    add_turn(session_factory, t, "fee 10 days ago", DOC, age_days=10)
    add_turn(session_factory, t, "fee 60 days ago", DOC, age_days=60)
    assert get(client, days=7).json()["total_questions"] == 1
    assert get(client).json()["total_questions"] == 2  # default 30 days
    assert get(client, days=90).json()["total_questions"] == 3
    assert get(client, days=7).json()["days"] == 7


@pytest.mark.parametrize("days", [0, -3, 366, "abc"])
def test_days_must_be_between_1_and_365(client, make_tenant, days):
    make_tenant("demo")
    assert get(client, days=days).status_code == 422


def test_needs_staff_credentials(client, make_tenant):
    make_tenant("demo")
    assert get(client, headers={}).status_code == 401
    assert get(client, headers={"X-Admin-Key": "wrong"}).status_code in (401, 403)


def test_unknown_tenant_is_404(client):
    assert get(client, slug="nobody").status_code == 404


def test_one_tenant_never_sees_another_tenants_numbers(client, make_tenant, session_factory):
    mine = make_tenant("demo")
    other = make_tenant("other")
    add_turn(session_factory, mine, "What is the fee?", DOC)
    add_turn(session_factory, other, "Hostel fee?", DB)
    add_turn(session_factory, other, "Dean of Law?", [], reason="model_declined")
    add_turn(session_factory, other, "placement package", DOC)
    a = get(client, "demo").json()
    b = get(client, "other").json()
    assert a["total_questions"] == 1 and a["by_source"]["database"] == 0
    assert a["unanswered_by_reason"] == [] and topic_counts(a)["hostel"] == 0
    assert b["total_questions"] == 3 and b["by_source"]["database"] == 1
    assert b["unanswered_by_reason"] == [{"reason": "model_declined", "count": 1}]


def test_hindi_questions_are_counted_by_topic(client, make_tenant, session_factory):
    t = make_tenant("demo")
    add_turn(session_factory, t, "फीस कितनी है?", DB)
    add_turn(session_factory, t, "आवेदन कैसे करें?", DOC)
    counts = topic_counts(get(client).json())
    assert counts["fees"] == 1 and counts["how_to_apply"] == 1
