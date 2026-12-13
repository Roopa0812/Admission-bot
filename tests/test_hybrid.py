import pytest

from app.rag.retriever import hybrid_search, keyword_search, vector_search
from app.services import ingestion
from tests.conftest import DIM, FakeLLM

QUERY = "do i need a migration certificate"

DOC = b"""# Admissions

## Fees

Tuition fee for CSE is 1,10,000 rupees per year.

## Dates

The entrance test is on 16 May 2027 at city centres.

## Hostel

Double sharing hostel room costs 1,05,000 including mess.

## Scholarships

Top rankers receive a tuition waiver for four years.

## Documents

Bring the mark sheets. A migration certificate is needed only for CBSE students.

## Transport

College buses run on forty routes across the city.
"""


class ScriptedLLM(FakeLLM):
    """Embeddings where the 'migration' chunk is semantically FAR from the query (cos ~0.2)
    while every other chunk is close (cos ~0.9). Pure vector search therefore ranks it last;
    only keyword matching can rescue it."""

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * DIM
        if text.strip().lower() == QUERY:
            v[0] = 1.0
        elif "migration" in text.lower():
            v[0], v[1] = 0.2, 0.98
        else:
            v[0], v[1] = 0.9, 0.436
            v[2 + (sum(map(ord, text)) % 50)] = 0.05  # tiny variation so ranks differ
        return v

    def embed(self, texts):
        return [self._vec(t) for t in texts]


def ingest(session_factory, settings, tenant, name, data, llm):
    with session_factory() as db:
        src = ingestion.create_source_from_upload(db, tenant, name, data, settings)
    ingestion.process_source(session_factory, llm, settings, src.id)
    return src


@pytest.fixture()
def kb(session_factory, settings, make_tenant):
    tenant = make_tenant("a")
    llm = ScriptedLLM()
    ingest(session_factory, settings, tenant, "guide.md", DOC, llm)
    return tenant, llm


def test_vector_only_misses_the_exact_term_chunk(session_factory, kb):
    tenant, llm = kb
    with session_factory() as db:
        hits = vector_search(db, llm, tenant.id, QUERY, k=3)
    assert all("migration" not in h.content.lower() for h in hits)


def test_hybrid_rescues_it_and_reports_real_cosine(session_factory, kb):
    tenant, llm = kb
    with session_factory() as db:
        hits = hybrid_search(db, llm, tenant.id, QUERY, k=3)
    migration = [h for h in hits if "migration" in h.content.lower()]
    assert migration, "hybrid search should surface the chunk containing the exact term"
    h = migration[0]
    assert h.bm25 > 0
    assert abs(h.score - 0.2) < 0.02  # cosine was computed, not defaulted to zero
    assert h.fused > 0


def test_keyword_search_alone(session_factory, kb):
    tenant, _ = kb
    with session_factory() as db:
        hits = keyword_search(db, tenant.id, "migration certificate", k=3)
    assert len(hits) == 1 and "CBSE" in hits[0].content
    with session_factory() as db:
        assert keyword_search(db, tenant.id, "zzzunknownzzz", k=3) == []


def test_hybrid_is_tenant_isolated(session_factory, settings, make_tenant, kb):
    _, llm = kb
    other = make_tenant("b")
    with session_factory() as db:
        assert hybrid_search(db, llm, other.id, QUERY, k=5) == []
        assert keyword_search(db, other.id, "migration", k=5) == []


def test_index_refreshes_after_new_upload_and_delete(session_factory, settings, kb):
    tenant, llm = kb
    with session_factory() as db:
        assert keyword_search(db, tenant.id, "swimming", k=3) == []
    src = ingest(
        session_factory, settings, tenant, "extra.md", b"# Sports\n\nThere is a swimming pool.", llm
    )
    with session_factory() as db:
        hits = keyword_search(db, tenant.id, "swimming", k=3)
        assert hits and hits[0].source_name == "extra.md"
        assert ingestion.delete_source(db, tenant, src.id)
    with session_factory() as db:
        assert keyword_search(db, tenant.id, "swimming", k=3) == []


def test_empty_knowledge_base(session_factory, make_tenant):
    tenant = make_tenant("empty")
    with session_factory() as db:
        assert hybrid_search(db, FakeLLM(), tenant.id, "anything", k=3) == []
