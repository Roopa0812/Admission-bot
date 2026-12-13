"""Runs the real vector-search path against Postgres + pgvector.

Skipped unless PG_TEST_URL is set, e.g.
    PG_TEST_URL=postgresql+psycopg://admission:admission@localhost:5433/admission_test pytest
The database must already exist; tables are created and dropped by this test.
"""

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.security import new_site_key
from app.db.base import Base
from app.db.models import Tenant
from app.rag.retriever import vector_search
from app.services import ingestion
from tests.conftest import FakeLLM

PG_URL = os.environ.get("PG_TEST_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="PG_TEST_URL not set")

FEES = b"# Fees\n\n## Hostel\n\nDouble sharing hostel room costs 1,05,000 per year.\n\n## Tuition\n\nCSE tuition is 1,10,000."
DATES = b"# Dates\n\nThe entrance test is on 16 May 2027."


@pytest.fixture()
def pg(tmp_path):
    engine = create_engine(PG_URL)
    with engine.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    settings = Settings(database_url=PG_URL, upload_dir=str(tmp_path))
    yield factory, settings
    Base.metadata.drop_all(engine)
    engine.dispose()


def _tenant(factory, slug):
    with factory() as db:
        t = Tenant(slug=slug, name=slug, site_key=new_site_key(), settings={})
        db.add(t)
        db.commit()
        return t


def test_hnsw_index_exists(pg):
    factory, _ = pg
    with factory() as db:
        idx = db.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_chunks_embedding_hnsw'")
        ).scalar()
    assert idx is not None and "hnsw" in idx and "vector_cosine_ops" in idx


def test_ingest_and_cosine_search_on_postgres(pg):
    factory, settings = pg
    tenant = _tenant(factory, "a")
    for name, data in [("fees.md", FEES), ("dates.md", DATES)]:
        with factory() as db:
            src = ingestion.create_source_from_upload(db, tenant, name, data, settings)
        ingestion.process_source(factory, FakeLLM(), settings, src.id)

    with factory() as db:
        hits = vector_search(db, FakeLLM(), tenant.id, "double sharing hostel room cost", k=3)
        assert hits[0].source_name == "fees.md"
        assert "hostel" in hits[0].content.lower()
        assert 0.0 < hits[0].score <= 1.0
        assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)

        hits = vector_search(db, FakeLLM(), tenant.id, "when is the entrance test", k=1)
        assert hits[0].source_name == "dates.md"


def test_tenant_isolation_on_postgres(pg):
    factory, settings = pg
    a, b = _tenant(factory, "a"), _tenant(factory, "b")
    with factory() as db:
        src = ingestion.create_source_from_upload(db, a, "fees.md", FEES, settings)
    ingestion.process_source(factory, FakeLLM(), settings, src.id)
    with factory() as db:
        assert vector_search(db, FakeLLM(), b.id, "hostel", k=5) == []
        assert len(vector_search(db, FakeLLM(), a.id, "hostel", k=5)) > 0


def test_hybrid_search_on_postgres_rescues_exact_term(pg):
    from app.rag.retriever import hybrid_search
    from tests.test_hybrid import DOC, QUERY, ScriptedLLM

    factory, settings = pg
    tenant = _tenant(factory, "hy")
    llm = ScriptedLLM()
    with factory() as db:
        src = ingestion.create_source_from_upload(db, tenant, "guide.md", DOC, settings)
    ingestion.process_source(factory, llm, settings, src.id)

    with factory() as db:
        vec = vector_search(db, llm, tenant.id, QUERY, k=3)
        assert all("migration" not in h.content.lower() for h in vec)
        hy = hybrid_search(db, llm, tenant.id, QUERY, k=3)
    found = [h for h in hy if "migration" in h.content.lower()]
    assert found and found[0].bm25 > 0
    assert abs(found[0].score - 0.2) < 0.02  # cosine computed by pgvector for a keyword-only hit


def test_answer_pipeline_on_postgres(pg):
    from app.services.answering import answer_question

    factory, settings = pg
    tenant = _tenant(factory, "ans")
    with factory() as db:
        t = db.get(Tenant, tenant.id)
        t.settings = {"escalation_email": "adm@x.test"}
        db.commit()
        db.refresh(t)
        tenant = t
    with factory() as db:
        src = ingestion.create_source_from_upload(db, tenant, "fees.md", FEES, settings)
    ingestion.process_source(factory, FakeLLM(), settings, src.id)

    with factory() as db:
        ok = answer_question(
            db,
            FakeLLM(reply="Costs 1,05,000 [1]"),
            settings,
            tenant,
            "hostel double sharing room cost",
        )
        assert not ok.escalate and ok.citations
        no = answer_question(
            db, FakeLLM(reply="NOT_FOUND"), settings, tenant, "hostel double sharing room cost"
        )
        assert no.escalate and "adm@x.test" in no.text


def test_website_crawl_and_incremental_recrawl_on_postgres(pg):
    """Real Postgres: JSON url filter, row lock, timezone handling, vector search with url."""
    import httpx
    from sqlalchemy import select

    from app.db.models import Chunk, KnowledgeSource
    from app.rag.retriever import hybrid_search
    from app.services import website
    from app.services.crawler import SafeFetcher
    from tests.web_helpers import fake_resolver, html, make_site

    factory, settings = pg
    settings = settings.model_copy(update={"scrape_delay_seconds": 0.0})
    pad = "This page has enough readable text so that it is indexed by the crawler. "
    pages = {
        "/": html("Home", f"<h1>Home</h1><p>{pad}</p><a href='/open'>o</a><a href='/old'>x</a>"),
        "/open": html(
            "Open", f"<h1>Open House</h1><p>Open house is on 14 February 2027. {pad}</p>"
        ),
        "/old": html("Old", f"<h1>Old</h1><p>Old page about curfew. {pad}</p>"),
    }

    def fetcher_factory(s):
        return SafeFetcher(
            s,
            transport=httpx.MockTransport(make_site(pages, "")),
            resolver=fake_resolver(),
            sleep=lambda x: None,
        )

    tenant = _tenant(factory, "web")
    with factory() as db:
        src = website.create_website_source(
            db, db.get(Tenant, tenant.id), "https://example.com/", settings, skip_verification=True
        )
    website.process_website_source(factory, FakeLLM(), settings, fetcher_factory, src.id)
    with factory() as db:
        s = db.get(KnowledgeSource, src.id)
        assert s.status == "ready" and s.config["page_count"] == 3 and s.config["chunk_count"] >= 3
        hits = hybrid_search(db, FakeLLM(), tenant.id, "open house 14 February")
        assert hits[0].url == "https://example.com/open"

    pages["/open"] = html("Open", f"<h1>Open House</h1><p>Moved to 21 March 2027. {pad}</p>")
    del pages["/old"]
    website.process_website_source(factory, FakeLLM(), settings, fetcher_factory, src.id)
    with factory() as db:
        urls = {c.meta["url"] for c in db.scalars(select(Chunk).where(Chunk.source_id == src.id))}
        assert urls == {"https://example.com/", "https://example.com/open"}
        hits = hybrid_search(db, FakeLLM(), tenant.id, "open house March")
        assert "21 March" in hits[0].content
        assert db.get(KnowledgeSource, src.id).config["report"]["changed"] == 1
        assert website.due_sources(db) == []  # fresh: nothing due (timezone-aware compare works)
