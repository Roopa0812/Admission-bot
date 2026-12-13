import json

import pytest

from app.db.models import Tenant
from app.services import ingestion
from tests.conftest import FakeLLM

ADMIN = {"X-Admin-Key": "test-admin-key"}
FEES = b"# Fees\n\n## Hostel\n\nDouble sharing hostel room costs 1,05,000 per year including mess.\n\n## Tuition\n\nCSE annual tuition fee is 1,10,000 rupees."
QUESTION = "hostel double sharing room fee"


@pytest.fixture()
def site(session_factory, settings, make_tenant):
    t = make_tenant("demo")
    with session_factory() as db:
        row = db.get(Tenant, t.id)
        row.name = "Demo College"
        row.settings = {"bot_name": "Admit Buddy", "escalation_email": "adm@demo.test"}
        db.commit()
        src = ingestion.create_source_from_upload(db, row, "fees.md", FEES, settings)
    ingestion.process_source(session_factory, FakeLLM(), settings, src.id)
    return t


def url(site, path):
    return f"/api/v1/public/{site.site_key}{path}"


def chat(client, site, message=QUESTION, token=None, **kw):
    return client.post(url(site, "/chat"), json={"message": message, "session_token": token}, **kw)


def sse_events(response):
    events, cur = [], {}
    for line in response.iter_lines():
        if line.startswith("event: "):
            cur = {"event": line[7:]}
        elif line.startswith("data: "):
            cur["data"] = json.loads(line[6:])
            events.append(cur)
    return events


# ---------------------------------------------------------------- basic flow
def test_chat_creates_session_and_answers_with_citations(client, llm, site):
    llm.reply = "Double sharing costs 1,05,000 [1]."
    r = chat(client, site)
    assert r.status_code == 200
    body = r.json()
    assert body["session_token"].startswith("v1.")
    assert body["answer"] == "Double sharing costs 1,05,000 [1]."
    assert body["escalate"] is False
    assert body["citations"][0]["source"] == "fees.md"


def test_conversation_memory_reaches_the_model(client, llm, site):
    llm.reply = "Answer one [1]."
    token = chat(client, site).json()["session_token"]
    llm.reply = "Answer two [1]."
    chat(client, site, "and what about tuition fee for CSE?", token=token)
    roles = [m["role"] for m in llm.last_messages]
    assert roles == ["system", "user", "assistant", "user"]
    assert llm.last_messages[1]["content"] == QUESTION
    assert llm.last_messages[2]["content"] == "Answer one [1]."


def test_history_endpoint_restores_the_conversation_in_order(client, llm, site):
    token = chat(client, site).json()["session_token"]
    chat(client, site, "tuition fee for CSE", token=token)
    r = client.get(url(site, "/history"), headers={"X-Session-Token": token})
    assert r.status_code == 200
    msgs = r.json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[0]["content"] == QUESTION


def test_token_can_be_sent_in_header_too(client, llm, site):
    token = chat(client, site).json()["session_token"]
    r = client.post(
        url(site, "/chat"), json={"message": "tuition fee"}, headers={"X-Session-Token": token}
    )
    assert r.status_code == 200 and r.json()["session_token"] == token


def test_irrelevant_question_escalates_without_calling_llm(client, llm, site):
    r = chat(client, site, "quantum chromodynamics lattice simulation")
    body = r.json()
    assert body["escalate"] is True and body["reason"] == "no_relevant_context"
    assert "adm@demo.test" in body["answer"]
    assert llm.calls == 0


# ---------------------------------------------------------------- validation & tokens
@pytest.mark.parametrize("msg", ["", "   ", "x" * 501])
def test_message_validation(client, site, msg):
    assert chat(client, site, msg).status_code == 422


def test_unknown_site_key(client, site):
    r = client.post("/api/v1/public/pk_nope/chat", json={"message": "hello there"})
    assert r.status_code == 404


def test_tampered_and_foreign_tokens_rejected(client, site, make_tenant, session_factory):
    token = chat(client, site).json()["session_token"]
    assert chat(client, site, token=token[:-3] + "abc").status_code == 401
    assert chat(client, site, token="garbage").status_code == 401

    other = make_tenant("other")
    with session_factory() as db:
        o = db.get(Tenant, other.id)
        assert o.site_key != site.site_key
    r = client.post(url(other, "/chat"), json={"message": QUESTION, "session_token": token})
    assert r.status_code == 401  # a token from one institution never works on another


def test_expired_token(client, settings, site):
    settings.session_ttl_hours = -1
    token = chat(client, site).json()["session_token"]
    r = chat(client, site, token=token)
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_history_requires_token(client, site):
    assert client.get(url(site, "/history")).status_code == 401


# ---------------------------------------------------------------- origin checks
def test_origin_rules(client, site, session_factory):
    assert chat(client, site).status_code == 200  # no Origin header (curl, server-side)
    assert chat(client, site, headers={"Origin": "http://localhost:3000"}).status_code == 200  # dev
    assert chat(client, site, headers={"Origin": "https://evil.example"}).status_code == 403

    with session_factory() as db:
        t = db.get(Tenant, site.id)
        t.allowed_domains = ["https://www.college.edu"]
        db.commit()
    assert chat(client, site, headers={"Origin": "https://www.college.edu/"}).status_code == 200
    assert chat(client, site, headers={"Origin": "https://WWW.College.edu"}).status_code == 200
    assert chat(client, site, headers={"Origin": "https://other.edu"}).status_code == 403


def test_origin_in_prod_mode_has_no_localhost_exception(client, settings, site):
    settings.app_env = "prod"
    assert chat(client, site, headers={"Origin": "http://localhost:3000"}).status_code == 403


# ---------------------------------------------------------------- limits
def test_ip_rate_limit(client, settings, site):
    settings.rate_limit_ip_per_minute = 3
    codes = [chat(client, site).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = chat(client, site)
    assert int(r.headers["Retry-After"]) >= 1


def test_session_rate_limit_is_per_session(client, settings, site):
    settings.rate_limit_session_per_minute = 2
    token = chat(client, site).json()["session_token"]
    assert chat(client, site, token=token).status_code == 200
    assert chat(client, site, token=token).status_code == 429
    assert chat(client, site).status_code == 200  # a different (new) session is fine


def test_conversation_length_cap(client, settings, site):
    settings.max_user_messages_per_session = 2
    token = chat(client, site).json()["session_token"]
    assert chat(client, site, token=token).status_code == 200
    r = chat(client, site, token=token)
    assert r.status_code == 429 and "too long" in r.json()["detail"]


def test_embedding_outage_returns_friendly_503(client, llm, site):
    llm.fail_embed = True
    r = chat(client, site)
    assert r.status_code == 503 and "temporarily unavailable" in r.json()["detail"]


# ---------------------------------------------------------------- streaming
def test_stream_event_sequence_and_persistence(client, llm, site):
    llm.reply = "Double sharing costs 1,05,000 [1]."
    with client.stream("POST", url(site, "/chat/stream"), json={"message": QUESTION}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = sse_events(r)
    kinds = [e["event"] for e in events]
    assert kinds[0] == "meta" and kinds[-1] == "done" and "token" in kinds
    streamed = "".join(e["data"]["text"] for e in events if e["event"] == "token")
    done = events[-1]["data"]
    assert streamed == done["answer"] == "Double sharing costs 1,05,000 [1]."
    assert done["citations"][0]["source"] == "fees.md" and done["escalate"] is False

    token = events[0]["data"]["session_token"]
    hist = client.get(url(site, "/history"), headers={"X-Session-Token": token}).json()
    assert [m["role"] for m in hist] == ["user", "assistant"]


def test_stream_declined_answer_hides_not_found_and_escalates(client, llm, site):
    llm.reply = "NOT_FOUND"
    with client.stream("POST", url(site, "/chat/stream"), json={"message": QUESTION}) as r:
        events = sse_events(r)
    text = "".join(e["data"]["text"] for e in events if e["event"] == "token")
    assert "NOT_FOUND" not in text and "adm@demo.test" in text
    assert events[-1]["data"]["escalate"] is True


def test_stream_midway_failure_still_finishes_cleanly(client, llm, site):
    llm.reply = "The fee is 1,05,000 per year and includes the mess charges."
    llm.stream_fail_after = 5
    with client.stream("POST", url(site, "/chat/stream"), json={"message": QUESTION}) as r:
        events = sse_events(r)
    assert events[-1]["event"] == "done" and events[-1]["data"]["escalate"] is True


def test_stream_reports_outage_as_error_event(client, llm, site):
    llm.fail_embed = True
    with client.stream("POST", url(site, "/chat/stream"), json={"message": QUESTION}) as r:
        events = sse_events(r)
    assert events[-1]["event"] == "error"
    assert "temporarily unavailable" in events[-1]["data"]["message"]


def test_stream_rejects_bad_requests_before_streaming(client, site):
    r = client.post(url(site, "/chat/stream"), json={"message": " "})
    assert r.status_code == 422
    r = client.post(url(site, "/chat/stream"), json={"message": "hi there", "session_token": "bad"})
    assert r.status_code == 401


# ---------------------------------------------------------------- human handoff + staff view
def test_handoff_and_staff_conversation_views(client, llm, site):
    llm.reply = "NOT_FOUND"
    token = chat(client, site, "What is the average placement package?").json()["session_token"]
    h = {"X-Session-Token": token}

    bad = client.post(url(site, "/escalate"), json={"contact": "not-a-contact"}, headers=h)
    assert bad.status_code == 422
    assert (
        client.post(url(site, "/escalate"), json={"contact": "ann@example.com"}).status_code == 401
    )
    ok = client.post(
        url(site, "/escalate"),
        json={"name": "Ann", "contact": "ann@example.com", "note": "Please call"},
        headers=h,
    )
    assert ok.status_code == 202

    convs = client.get("/api/v1/admin/demo/conversations?escalated=true", headers=ADMIN).json()
    assert len(convs) == 1
    assert convs[0]["handoff"]["contact"] == "ann@example.com"
    assert convs[0]["first_question"] == "What is the average placement package?"
    assert convs[0]["message_count"] == 2

    detail = client.get(f"/api/v1/admin/demo/conversations/{convs[0]['id']}", headers=ADMIN).json()
    assert [m["role"] for m in detail] == ["user", "assistant"]

    gaps = client.get("/api/v1/admin/demo/unanswered", headers=ADMIN).json()
    assert gaps[0]["question"] == "What is the average placement package?"
    assert gaps[0]["reason"] in ("model_declined", "no_relevant_context")  # either safety net


def test_staff_endpoints_need_key_and_respect_tenant_boundaries(client, llm, site, make_tenant):
    token = chat(client, site).json()["session_token"]
    assert client.get("/api/v1/admin/demo/conversations").status_code == 401

    make_tenant("other")
    mine = client.get("/api/v1/admin/demo/conversations", headers=ADMIN).json()
    assert len(mine) == 1
    assert client.get("/api/v1/admin/other/conversations", headers=ADMIN).json() == []
    r = client.get(f"/api/v1/admin/other/conversations/{mine[0]['id']}", headers=ADMIN)
    assert r.status_code == 404
    assert token  # session exists only under its own tenant


def test_demo_page_is_served(client):
    r = client.get("/demo")
    assert r.status_code == 200 and "Admission Assistant" in r.text
    assert "/chat-assets/chat.js" in r.text  # the page logic lives in a CSP-friendly file
    js = client.get("/chat-assets/chat.js")
    assert js.status_code == 200 and "/chat/stream" in js.text
