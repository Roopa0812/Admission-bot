from pathlib import Path

import pytest
from sqlalchemy import select

from app.db.models import Chunk, KnowledgeSource
from app.db.tenancy import tenant_select
from app.rag.retriever import vector_search
from app.services import ingestion
from tests.conftest import FakeLLM

FEES_MD = b"""# Fees

## B.Tech Merit quota

CSE annual tuition fee is 1,10,000 rupees.

## Hostel

Double sharing hostel room costs 1,05,000 per year including mess.
"""
DATES_MD = b"# Dates\n\nThe entrance test is on 16 May 2027. Applications close on 30 April 2027."
DOCS_MD = b"# Documents\n\nBring the 10th mark sheet, 12th mark sheet and transfer certificate."


def upload(session_factory, settings, tenant, name, data, llm=None):
    with session_factory() as db:
        src = ingestion.create_source_from_upload(db, tenant, name, data, settings)
    ingestion.process_source(session_factory, llm or FakeLLM(), settings, src.id)
    with session_factory() as db:
        return db.get(KnowledgeSource, src.id)


def test_upload_and_process_marks_ready(session_factory, settings, make_tenant):
    tenant = make_tenant()
    src = upload(session_factory, settings, tenant, "fees.md", FEES_MD)
    assert src.status == "ready"
    assert src.config["chunk_count"] >= 2
    assert src.last_synced_at is not None
    assert Path(src.config["stored_path"]).exists()
    with session_factory() as db:
        chunks = db.scalars(select(Chunk).where(Chunk.source_id == src.id)).all()
    assert len(chunks) == src.config["chunk_count"]
    assert any(c.meta.get("heading") == "Fees > Hostel" for c in chunks)
    assert all(len(c.embedding) == 1024 for c in chunks)


def test_duplicate_upload_rejected(session_factory, settings, make_tenant):
    tenant = make_tenant()
    upload(session_factory, settings, tenant, "fees.md", FEES_MD)
    with session_factory() as db, pytest.raises(ingestion.UploadError) as e:
        ingestion.create_source_from_upload(db, tenant, "copy-of-fees.md", FEES_MD, settings)
    assert e.value.status_code == 409


def test_same_file_allowed_for_different_tenants(session_factory, settings, make_tenant):
    a, b = make_tenant("a"), make_tenant("b")
    assert upload(session_factory, settings, a, "fees.md", FEES_MD).status == "ready"
    assert upload(session_factory, settings, b, "fees.md", FEES_MD).status == "ready"


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("virus.exe", b"MZ...", 415),
        ("empty.md", b"", 400),
        ("fake.pdf", b"not a pdf", 415),
        ("fake.docx", b"not a zip", 415),
    ],
)
def test_upload_validation(session_factory, settings, make_tenant, name, data, code):
    tenant = make_tenant()
    with session_factory() as db, pytest.raises(ingestion.UploadError) as e:
        ingestion.create_source_from_upload(db, tenant, name, data, settings)
    assert e.value.status_code == code


def test_oversized_upload_rejected(session_factory, settings, make_tenant):
    tenant = make_tenant()
    big = b"a" * (settings.max_upload_mb * 1024 * 1024 + 1)
    with session_factory() as db, pytest.raises(ingestion.UploadError) as e:
        ingestion.create_source_from_upload(db, tenant, "big.txt", big, settings)
    assert e.value.status_code == 413


def test_path_traversal_filename_is_sanitised():
    assert ingestion.safe_filename("../../etc/passwd") == "passwd"
    assert ingestion.safe_filename("C:\\temp\\my file (1).pdf") == "my file _1_.pdf"


def test_embedding_outage_marks_source_failed(session_factory, settings, make_tenant):
    tenant = make_tenant()
    src = upload(
        session_factory, settings, tenant, "fees.md", FEES_MD, llm=FakeLLM(fail_embed=True)
    )
    assert src.status == "failed"
    assert "embedding service down" in src.error
    with session_factory() as db:
        assert db.scalars(select(Chunk)).first() is None  # nothing half-written


def test_unparseable_file_marks_failed_with_friendly_error(session_factory, settings, make_tenant):
    tenant = make_tenant()
    src = upload(session_factory, settings, tenant, "broken.docx", b"PK this is not a real docx")
    assert src.status == "failed"
    assert "valid .docx" in src.error


def test_wrong_embedding_dimension_is_caught(session_factory, settings, make_tenant):
    class TinyLLM(FakeLLM):
        def embed(self, texts):
            return [[0.1, 0.2] for _ in texts]

    tenant = make_tenant()
    src = upload(session_factory, settings, tenant, "fees.md", FEES_MD, llm=TinyLLM())
    assert src.status == "failed"
    assert "dimension" in src.error


def test_reprocessing_does_not_duplicate_chunks(session_factory, settings, make_tenant):
    tenant = make_tenant()
    src = upload(session_factory, settings, tenant, "fees.md", FEES_MD)
    ingestion.process_source(session_factory, FakeLLM(), settings, src.id)
    with session_factory() as db:
        count = len(db.scalars(select(Chunk).where(Chunk.source_id == src.id)).all())
    assert count == src.config["chunk_count"]


def test_delete_source_removes_chunks_and_file(session_factory, settings, make_tenant):
    tenant = make_tenant()
    src = upload(session_factory, settings, tenant, "fees.md", FEES_MD)
    path = Path(src.config["stored_path"])
    with session_factory() as db:
        assert ingestion.delete_source(db, tenant, src.id) is True
    with session_factory() as db:
        assert db.scalars(select(Chunk)).first() is None
        assert db.get(KnowledgeSource, src.id) is None
    assert not path.exists()


def test_search_ranks_relevant_chunk_first(session_factory, settings, make_tenant):
    tenant = make_tenant()
    for name, data in [("fees.md", FEES_MD), ("dates.md", DATES_MD), ("docs.md", DOCS_MD)]:
        upload(session_factory, settings, tenant, name, data)
    llm = FakeLLM()
    with session_factory() as db:
        hits = vector_search(db, llm, tenant.id, "hostel room cost double sharing", k=3)
        assert "hostel" in hits[0].content.lower()
        assert hits[0].source_name == "fees.md"
        assert hits[0].score >= hits[1].score

        hits = vector_search(db, llm, tenant.id, "when is the entrance test", k=2)
        assert hits[0].source_name == "dates.md"

        hits = vector_search(db, llm, tenant.id, "which certificates should I bring", k=2)
        assert hits[0].source_name == "docs.md"


def test_search_never_crosses_tenants(session_factory, settings, make_tenant):
    a, b = make_tenant("a"), make_tenant("b")
    upload(session_factory, settings, a, "fees.md", FEES_MD)
    with session_factory() as db:
        assert vector_search(db, FakeLLM(), b.id, "hostel fee", k=5) == []
        assert len(vector_search(db, FakeLLM(), a.id, "hostel fee", k=5)) > 0
        # and the isolation helper itself
        assert db.scalars(tenant_select(Chunk, b.id)).first() is None
