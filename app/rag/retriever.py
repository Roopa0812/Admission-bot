"""Retrieval: vector search, keyword (BM25) search, and hybrid fusion.

Every query is tenant-scoped, so one institution can never see another's chunks.

Hybrid = Reciprocal Rank Fusion (RRF) of the vector ranking and the BM25 ranking. RRF only uses
ranks, so the two score scales (cosine vs BM25) never need to be calibrated against each other.
"""

import math
import uuid
from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Chunk, KnowledgeSource
from app.db.tenancy import tenant_select
from app.llm.base import LLMProvider
from app.rag.bm25 import ChunkDoc, get_tenant_index
from app.rag.text import terms


@dataclass
class Hit:
    chunk_id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    page: int | None
    heading: str | None
    content: str
    score: float  # cosine similarity to the query (higher is better)
    bm25: float = 0.0  # keyword score (0 = no query term matched)
    fused: float = 0.0  # RRF score used for the final ordering in hybrid mode
    url: str | None = None  # web page the chunk came from (website sources only)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def vector_search(
    db: Session,
    llm: LLMProvider,
    tenant_id: uuid.UUID,
    query: str,
    k: int = 5,
    query_vec: list[float] | None = None,
) -> list[Hit]:
    qv = query_vec if query_vec is not None else llm.embed([query])[0]
    stmt = tenant_select(Chunk, tenant_id).where(Chunk.embedding.is_not(None))
    stmt = stmt.join(KnowledgeSource, Chunk.source_id == KnowledgeSource.id).where(
        KnowledgeSource.tenant_id == tenant_id
    )

    if db.get_bind().dialect.name == "postgresql":
        distance = Chunk.embedding.cosine_distance(qv)
        rows = db.execute(
            stmt.add_columns(KnowledgeSource.name, distance.label("distance"))
            .order_by(distance)
            .limit(k)
        ).all()
        scored = [(c, name, 1.0 - float(d)) for c, name, d in rows]
    else:  # SQLite (unit tests): brute-force in Python
        rows = db.execute(stmt.add_columns(KnowledgeSource.name)).all()
        scored = sorted(
            ((c, name, _cosine(qv, c.embedding)) for c, name in rows), key=lambda t: -t[2]
        )[:k]

    return [
        Hit(
            chunk_id=c.id,
            source_id=c.source_id,
            source_name=name,
            page=c.page,
            heading=(c.meta or {}).get("heading"),
            content=c.content,
            score=round(score, 4),
            url=(c.meta or {}).get("url"),
        )
        for c, name, score in scored
    ]


def _cosine_for_ids(
    db: Session, tenant_id: uuid.UUID, ids: list[uuid.UUID], qv: list[float]
) -> dict[uuid.UUID, float]:
    """Cosine similarity of the query to specific chunks (for keyword-only candidates)."""
    if not ids:
        return {}
    stmt = select(Chunk.id).where(Chunk.tenant_id == tenant_id, Chunk.id.in_(ids))
    if db.get_bind().dialect.name == "postgresql":
        distance = Chunk.embedding.cosine_distance(qv)
        rows = db.execute(stmt.add_columns(distance)).all()
        return {cid: 1.0 - float(d) for cid, d in rows if d is not None}
    rows = db.execute(stmt.add_columns(Chunk.embedding)).all()
    return {cid: _cosine(qv, emb) for cid, emb in rows if emb is not None}


def _doc_to_hit(d: ChunkDoc, score: float) -> Hit:
    return Hit(
        chunk_id=d.chunk_id,
        source_id=d.source_id,
        source_name=d.source_name,
        page=d.page,
        heading=d.heading,
        content=d.content,
        score=round(score, 4),
        url=d.url,
    )


def keyword_search(db: Session, tenant_id: uuid.UUID, query: str, k: int = 5) -> list[Hit]:
    index = get_tenant_index(db, tenant_id)
    scores = index.bm25.scores(terms(query))
    top = sorted(scores.items(), key=lambda t: -t[1])[:k]
    return [replace(_doc_to_hit(index.docs[i], 0.0), bm25=round(s, 4)) for i, s in top]


def hybrid_search(
    db: Session,
    llm: LLMProvider,
    tenant_id: uuid.UUID,
    query: str,
    k: int = 5,
    candidates: int = 20,
    rrf_k: int = 60,
) -> list[Hit]:
    qv = llm.embed([query])[0]
    vec_hits = vector_search(db, llm, tenant_id, query, k=candidates, query_vec=qv)

    index = get_tenant_index(db, tenant_id)
    bm_scores = index.bm25.scores(terms(query))
    bm_top = sorted(bm_scores.items(), key=lambda t: -t[1])[:candidates]

    fused: dict[uuid.UUID, float] = {}
    for rank, h in enumerate(vec_hits):
        fused[h.chunk_id] = fused.get(h.chunk_id, 0.0) + 1.0 / (rrf_k + rank + 1)
    for rank, (i, _) in enumerate(bm_top):
        cid = index.docs[i].chunk_id
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (rrf_k + rank + 1)

    winners = sorted(fused, key=lambda cid: -fused[cid])[:k]
    by_id = {h.chunk_id: h for h in vec_hits}

    # Keyword-only winners have no cosine yet; compute it so every hit carries a similarity.
    missing = [cid for cid in winners if cid not in by_id]
    extra_cos = _cosine_for_ids(db, tenant_id, missing, qv)

    result = []
    for cid in winners:
        if cid in by_id:
            hit = by_id[cid]
        else:
            hit = _doc_to_hit(index.docs[index.pos[cid]], extra_cos.get(cid, 0.0))
        i = index.pos.get(cid)
        hit.bm25 = round(bm_scores.get(i, 0.0), 4) if i is not None else 0.0
        hit.fused = round(fused[cid], 5)
        result.append(hit)
    return result
