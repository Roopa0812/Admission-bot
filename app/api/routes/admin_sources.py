"""Knowledge-base management for institution staff.

Staff can read; admins and owners can upload and delete (see app/api/auth.py).
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import require_role
from app.api.deps import get_session_factory, get_tenant
from app.core.config import Settings, get_settings
from app.db.models import Tenant
from app.db.session import get_db
from app.llm.base import LLMProvider
from app.llm.factory import get_llm
from app.rag.retriever import hybrid_search, keyword_search, vector_search
from app.services import answering, ingestion

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}",
    tags=["admin: knowledge base"],
    dependencies=[Depends(require_role("staff"))],
)


class SourceOut(BaseModel):
    id: uuid.UUID
    type: str
    name: str
    status: str
    error: str | None
    chunk_count: int | None
    last_synced_at: datetime | None
    created_at: datetime
    url: str | None = None
    page_count: int | None = None
    refresh_hours: int | None = None
    report: dict | None = None


def _to_out(s) -> SourceOut:
    return SourceOut(
        id=s.id,
        type=s.type,
        name=s.name,
        status=s.status,
        error=s.error,
        chunk_count=(s.config or {}).get("chunk_count"),
        last_synced_at=s.last_synced_at,
        created_at=s.created_at,
        url=(s.config or {}).get("url"),
        page_count=(s.config or {}).get("page_count"),
        refresh_hours=(s.config or {}).get("refresh_hours"),
        report=(s.config or {}).get("report"),
    )


@router.post(
    "/sources/upload",
    response_model=SourceOut,
    status_code=202,
    dependencies=[Depends(require_role("admin"))],
)
def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
    session_factory=Depends(get_session_factory),
) -> SourceOut:
    # Read at most limit+1 bytes so an oversized upload can't exhaust memory.
    limit = settings.max_upload_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    try:
        source = ingestion.create_source_from_upload(
            db, tenant, file.filename or "upload", data, settings
        )
    except ingestion.UploadError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    background.add_task(ingestion.process_source, session_factory, llm, settings, source.id)
    return _to_out(source)


@router.get("/sources", response_model=list[SourceOut])
def list_sources(tenant: Tenant = Depends(get_tenant), db: Session = Depends(get_db)):
    return [_to_out(s) for s in ingestion.list_sources(db, tenant)]


@router.delete(
    "/sources/{source_id}", status_code=204, dependencies=[Depends(require_role("admin"))]
)
def delete_source(
    source_id: uuid.UUID, tenant: Tenant = Depends(get_tenant), db: Session = Depends(get_db)
) -> None:
    if not ingestion.delete_source(db, tenant, source_id):
        raise HTTPException(status_code=404, detail="Source not found")


class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    k: int = Field(default=5, ge=1, le=20)
    mode: Literal["hybrid", "vector", "keyword"] = "hybrid"


class HitOut(BaseModel):
    source_name: str
    page: int | None
    heading: str | None
    score: float  # cosine similarity
    bm25: float  # keyword score
    content: str
    url: str | None = None


@router.post("/search", response_model=list[HitOut])
def search(
    body: SearchIn,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
) -> list[HitOut]:
    """Debug endpoint to inspect retrieval quality."""
    if body.mode == "vector":
        hits = vector_search(db, llm, tenant.id, body.query, body.k)
    elif body.mode == "keyword":
        hits = keyword_search(db, tenant.id, body.query, body.k)
    else:
        hits = hybrid_search(
            db,
            llm,
            tenant.id,
            body.query,
            k=body.k,
            candidates=settings.retrieval_candidates,
            rrf_k=settings.rrf_k,
        )
    return [
        HitOut(
            source_name=h.source_name,
            page=h.page,
            heading=h.heading,
            score=h.score,
            bm25=h.bm25,
            content=h.content,
            url=h.url,
        )
        for h in hits
    ]


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


class CitationOut(BaseModel):
    n: int
    source_name: str
    heading: str | None
    page: int | None
    snippet: str
    url: str | None = None


class AnswerOut(BaseModel):
    answer: str
    citations: list[CitationOut]
    escalate: bool
    reason: str | None
    top_score: float
    keyword_coverage: float


@router.post("/ask", response_model=AnswerOut)
def ask(
    body: AskIn,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
) -> AnswerOut:
    """Try the full RAG answer pipeline. The public chat endpoint (no login) comes in Phase 4."""
    a = answering.answer_question(db, llm, settings, tenant, body.question)
    return AnswerOut(
        answer=a.text,
        citations=[CitationOut(**vars(c)) for c in a.citations],
        escalate=a.escalate,
        reason=a.reason,
        top_score=round(a.top_score, 3),
        keyword_coverage=round(a.keyword_coverage, 2),
    )
