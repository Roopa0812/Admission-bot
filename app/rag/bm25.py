"""A small BM25 (Okapi) index, kept in memory per tenant.

Why in memory instead of Postgres full-text search: identical behaviour on SQLite (tests) and
Postgres, no dependence on database locale for Tamil/Hindi, and real BM25 scoring. An institution
has hundreds to a few thousand chunks, which is tiny. If a tenant ever grows to hundreds of
thousands of chunks, switch this module to a Postgres GIN index behind the same interface.
"""

import math
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Chunk, KnowledgeSource
from app.rag.text import terms


class Bm25Index:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.doc_len = [len(d) for d in docs]
        self.avgdl = (sum(self.doc_len) / self.n) if self.n else 1.0
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for i, doc in enumerate(docs):
            for term, tf in Counter(doc).items():
                self.postings[term].append((i, tf))

    def scores(self, query_terms: list[str]) -> dict[int, float]:
        """BM25 score for every document that contains at least one query term."""
        out: dict[int, float] = defaultdict(float)
        for term in set(query_terms):
            plist = self.postings.get(term)
            if not plist:
                continue
            df = len(plist)
            idf = math.log(1 + (self.n - df + 0.5) / (df + 0.5))
            for i, tf in plist:
                norm = tf + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl)
                out[i] += idf * tf * (self.k1 + 1) / norm
        return dict(out)


@dataclass
class ChunkDoc:
    chunk_id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    page: int | None
    heading: str | None
    content: str
    terms: frozenset[str]
    url: str | None = None


@dataclass
class TenantIndex:
    fingerprint: tuple
    docs: list[ChunkDoc]
    pos: dict[uuid.UUID, int]
    bm25: Bm25Index


_cache: dict[uuid.UUID, TenantIndex] = {}


def _fingerprint(db: Session, tenant_id: uuid.UUID) -> tuple:
    count, newest = db.execute(
        select(func.count(Chunk.id), func.max(Chunk.created_at)).where(Chunk.tenant_id == tenant_id)
    ).one()
    return (count, str(newest))


def invalidate_tenant_index(tenant_id: uuid.UUID) -> None:
    """Drop the cached index. Called after bulk chunk changes (e.g. a website re-crawl) so the
    next search always rebuilds from the database."""
    _cache.pop(tenant_id, None)


def get_tenant_index(db: Session, tenant_id: uuid.UUID) -> TenantIndex:
    """Return the tenant's index, rebuilding it when chunks were added or removed."""
    fp = _fingerprint(db, tenant_id)
    cached = _cache.get(tenant_id)
    if cached is not None and cached.fingerprint == fp:
        return cached

    rows = db.execute(
        select(
            Chunk.id,
            Chunk.source_id,
            KnowledgeSource.name,
            Chunk.page,
            Chunk.meta,
            Chunk.content,
        )
        .join(KnowledgeSource, Chunk.source_id == KnowledgeSource.id)
        .where(Chunk.tenant_id == tenant_id, KnowledgeSource.tenant_id == tenant_id)
        .order_by(KnowledgeSource.name, Chunk.chunk_index)
    ).all()

    docs, token_lists = [], []
    for cid, sid, sname, page, meta, content in rows:
        heading = (meta or {}).get("heading")
        url = (meta or {}).get("url")
        toks = terms(f"{heading}\n{content}" if heading else content)
        token_lists.append(toks)
        docs.append(ChunkDoc(cid, sid, sname, page, heading, content, frozenset(toks), url))

    index = TenantIndex(
        fingerprint=fp,
        docs=docs,
        pos={d.chunk_id: i for i, d in enumerate(docs)},
        bm25=Bm25Index(token_lists),
    )
    _cache[tenant_id] = index
    return index
