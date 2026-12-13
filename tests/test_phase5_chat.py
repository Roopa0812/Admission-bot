import json
import uuid

from sqlalchemy.exc import OperationalError

from app.db.models import Tenant
from app.db.session import get_db
from app.rag.retriever import Hit
from app.services import chat, ingestion
from app.services.answering import Answer, _citations
from tests.conftest import FakeLLM
from tests.test_public_chat_api import sse_events, url


def test_citation_carries_page_url():
    h = Hit(
        uuid.uuid4(),
        uuid.uuid4(),
        "Main site",
        None,
        "Open House",
        "text",
        0.7,
        url="https://e.com/o",
    )
    c = _citations("It is on Saturday [1]", [h])
    assert c[0].url == "https://e.com/o"
    a = Answer(text="x", citations=c)
    assert chat.answer_payload(a)["citations"][0]["url"] == "https://e.com/o"


def test_document_citation_url_is_none():
    h = Hit(uuid.uuid4(), uuid.uuid4(), "f.md", None, None, "t", 0.5)
    assert _citations("[1]", [h])[0].url is None


def test_stream_sends_status_events_before_tokens(
    client, llm, session_factory, settings, make_tenant
):
    t = make_tenant("demo")
    with session_factory() as db:
        row = db.get(Tenant, t.id)
        src = ingestion.create_source_from_upload(
            db,
            row,
            "fees.md",
            b"# Fees\n\n## Hostel\n\nDouble sharing room costs 1,05,000 per year.",
            settings,
        )
    ingestion.process_source(session_factory, FakeLLM(), settings, src.id)
    llm.reply = "It costs 1,05,000 [1]."
    with client.stream(
        "POST", url(t, "/chat/stream"), json={"message": "hostel double sharing room fee"}
    ) as r:
        events = sse_events(r)
    kinds = [e["event"] for e in events]
    assert kinds[:3] == ["meta", "status", "status"]
    assert events[1]["data"]["text"] == "Searching the admission documents..."
    assert events[2]["data"]["text"] == "Writing the answer..."
    assert kinds.index("status") < kinds.index("token") and kinds[-1] == "done"


def test_stream_declined_before_llm_skips_writing_status(client, llm, make_tenant):
    t = make_tenant("demo")  # empty knowledge base -> gate refuses
    with client.stream(
        "POST", url(t, "/chat/stream"), json={"message": "anything at all here"}
    ) as r:
        kinds = [e["event"] for e in sse_events(r)]
    assert kinds.count("status") == 1 and "token" in kinds and kinds[-1] == "done"


def test_database_down_returns_503_not_a_hang(client, make_tenant):
    def broken():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))
        yield  # pragma: no cover

    client.app.dependency_overrides[get_db] = broken
    r = client.get("/api/v1/public/pk_x/config")
    assert r.status_code == 503
    assert "temporarily unavailable" in r.json()["detail"]
    assert r.headers["retry-after"] == "10"


def test_postgres_engine_gets_connect_timeout():
    from app.core.config import get_settings

    assert get_settings().db_connect_timeout_seconds == 5
    assert json.dumps({}) == "{}"


def _hit(name, content):
    return Hit(uuid.uuid4(), uuid.uuid4(), name, None, None, content, 0.5)


def test_uncited_answer_is_attributed_to_the_matching_passage_not_blindly_to_the_first():
    hostel = _hit("05_hostel_and_facilities.md", "Hostel rooms include mess, Wi-Fi and weekly laundry service.")
    steps = _hit("how_to_apply.md", "Register on the admissions portal, fill the application form, pay the application fee online.")
    answer = "To apply: register on the admissions portal, fill the application form and pay the application fee online."
    cites = _citations(answer, [hostel, steps])  # model forgot to write [n]
    assert [c.source_name for c in cites] == ["how_to_apply.md"]
    assert cites[0].n == 2


def test_uncited_answer_with_no_overlapping_passage_cites_the_first_one():
    """Since fix4 an answer without [n] cites the passage sharing the most terms with it, and
    passage 1 when nothing overlaps (it used to show no source at all)."""
    only = _hit("05_hostel_and_facilities.md", "Hostel rooms include mess and laundry.")
    cites = _citations("Counselling starts in July after the entrance test results.", [only])
    assert [c.n for c in cites] == [1]
