"""Website knowledge sources: create, crawl, incremental re-crawl, scheduling.

Re-crawl strategy (cheap and safe):
  * every page's text hash is kept in source.config["pages"][url]
  * only NEW or CHANGED pages are chunked and embedded again
  * pages that are now 404/410, noindex or blocked by robots.txt are deleted
  * pages we merely failed to reach this time are KEPT
  * if the crawl finds nothing (site down), the old content is never wiped
  * embeddings are computed BEFORE anything is deleted, so a failure leaves the old data intact
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Chunk, KnowledgeSource, SourceStatus, SourceType, Tenant
from app.db.tenancy import tenant_select
from app.llm.base import LLMProvider
from app.rag.bm25 import invalidate_tenant_index
from app.rag.chunking import chunk_pages
from app.rag.parsers import ParsedPage
from app.services import domains
from app.services.crawler import SafeFetcher, crawl, domain_of, normalize_url
from app.services.ingestion import embed_texts

log = logging.getLogger(__name__)

FetcherFactory = Callable[[Settings], SafeFetcher]
RETRY_AFTER_FAILURE = timedelta(hours=1)
STUCK_AFTER = timedelta(hours=2)


class WebsiteError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat them as UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _parse(ts: str | None) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(ts)) if ts else None
    except ValueError:
        return None


def _same_page(a: str, b: str) -> bool:
    """Same address ignoring http/https and www., so www.x.edu and x.edu count as duplicates."""
    pa, pb = urlsplit(a), urlsplit(b)
    return (domain_of(a), pa.path or "/", pa.query) == (domain_of(b), pb.path or "/", pb.query)


def create_website_source(
    db: Session,
    tenant: Tenant,
    url: str,
    settings: Settings,
    name: str | None = None,
    max_pages: int | None = None,
    refresh_hours: int | None = None,
    skip_verification: bool = False,
) -> KnowledgeSource:
    start = normalize_url(url)
    if start is None:
        raise WebsiteError("Please give a full http(s) web address, e.g. https://www.college.edu/")
    domain = domain_of(start)
    if not skip_verification and not domains.is_verified(tenant, domain):
        raise WebsiteError(
            f"Verify that you own '{domain}' first (POST /domains, then POST /domains/verify).", 403
        )
    existing = list(
        db.scalars(
            tenant_select(KnowledgeSource, tenant.id).where(
                KnowledgeSource.type == SourceType.website.value
            )
        )
    )
    if len(existing) >= settings.max_website_sources_per_tenant:
        raise WebsiteError(
            f"Limit reached: at most {settings.max_website_sources_per_tenant} websites per "
            "institution. Delete one first.",
            409,
        )
    if any(_same_page(s.config.get("url", ""), start) for s in existing):
        raise WebsiteError("This website address was already added.", 409)

    hours = settings.default_refresh_hours if refresh_hours is None else refresh_hours
    source = KnowledgeSource(
        tenant_id=tenant.id,
        type=SourceType.website.value,
        name=(name or domain)[:300],
        status=SourceStatus.pending.value,
        config={
            "url": start,
            "domain": domain,
            "max_pages": max(1, min(max_pages or 30, settings.scrape_max_pages_cap)),
            "refresh_hours": max(0, min(hours, 24 * 30)),  # 0 = only when staff press "resync"
            "pages": {},
        },
    )
    db.add(source)
    db.commit()
    return source


def mark_pending(db: Session, tenant: Tenant, source_id: uuid.UUID, now: datetime | None = None):
    """For 'resync': queue a crawl. Raises 404/400/409 style errors."""
    source = db.scalars(
        tenant_select(KnowledgeSource, tenant.id).where(KnowledgeSource.id == source_id)
    ).first()
    if source is None:
        raise WebsiteError("Source not found", 404)
    if source.type != SourceType.website.value:
        raise WebsiteError("Only website sources can be re-crawled.", 400)
    if is_crawling(source, now or datetime.now(UTC)):
        raise WebsiteError("This website is being crawled right now.", 409)
    source.status = SourceStatus.pending.value
    db.commit()
    return source


def is_crawling(source: KnowledgeSource, now: datetime) -> bool:
    if source.status != SourceStatus.processing.value:
        return False
    started = _parse(source.config.get("crawl_started_at"))
    return started is None or now - started < STUCK_AFTER


def _set(source: KnowledgeSource, **updates) -> None:
    source.config = {**source.config, **updates}  # reassign: JSON columns don't track mutation


def process_website_source(
    session_factory: Callable[[], Session],
    llm: LLMProvider,
    settings: Settings,
    fetcher_factory: FetcherFactory,
    source_id: uuid.UUID,
) -> None:
    """Crawl one website source and update its chunks. Never raises."""
    now = datetime.now(UTC)
    with session_factory() as db:
        source = db.get(KnowledgeSource, source_id, with_for_update=True)
        if source is None or source.type != SourceType.website.value:
            return
        if is_crawling(source, now):
            return  # someone else is already on it
        source.status = SourceStatus.processing.value
        source.error = None
        _set(source, crawl_started_at=now.isoformat())
        db.commit()
        try:
            _run(db, source, llm, settings, fetcher_factory)
        except Exception as e:  # noqa: BLE001 - background job: record, don't crash
            db.rollback()
            log.exception("Website crawl failed for %s", source_id)
            _fail(db, source_id, f"Crawl failed: {e}")


def _fail(db: Session, source_id: uuid.UUID, message: str) -> None:
    source = db.get(KnowledgeSource, source_id)
    if source is not None:
        source.status = SourceStatus.failed.value
        source.error = message[:1000]
        _set(source, last_attempt_at=datetime.now(UTC).isoformat())
        db.commit()


def _run(db, source, llm, settings, fetcher_factory) -> None:
    cfg = source.config
    old_pages: dict[str, dict] = dict(cfg.get("pages", {}))
    with fetcher_factory(settings) as fetcher:
        pages, report = crawl(
            cfg["url"], fetcher, settings, cfg.get("max_pages", 30), extra_seeds=list(old_pages)
        )

    if not pages:
        reason = report.errors[0] if report.errors else "no indexable pages were found"
        kept = " Previous content was kept." if old_pages else ""
        _set(source, report=report.to_dict())
        _fail(db, source.id, f"The crawl found nothing ({reason}).{kept}")
        return

    new_pages = {p.url: p for p in pages}
    changed = [p for p in pages if old_pages.get(p.url, {}).get("hash") != p.content_hash]
    removed = [u for u in old_pages if u in report.gone and u not in new_pages]

    # 1) chunk + embed changed pages first: if this fails nothing has been deleted yet
    prepared: dict[str, list] = {}
    for p in changed:
        prepared[p.url] = chunk_pages(
            [ParsedPage(p.text)], settings.chunk_size, settings.chunk_overlap
        )
    all_chunks = [(u, c) for u, cs in prepared.items() for c in cs]
    vectors = embed_texts(llm, [c.embed_text for _, c in all_chunks], settings)

    # 2) swap the changed/removed pages' chunks in one transaction
    stale = [p.url for p in changed] + removed
    if stale:
        for url in stale:
            db.execute(
                delete(Chunk).where(
                    Chunk.source_id == source.id,
                    Chunk.tenant_id == source.tenant_id,
                    Chunk.meta["url"].as_string() == url,
                )
            )
    base = (
        db.scalar(select(func.max(Chunk.chunk_index)).where(Chunk.source_id == source.id)) or -1
    ) + 1
    stamp = datetime.now(UTC)
    titles = {p.url: p.title for p in pages}
    db.add_all(
        Chunk(
            tenant_id=source.tenant_id,
            source_id=source.id,
            chunk_index=base + i,
            content=c.content,
            page=None,
            meta={
                **({"heading": c.heading} if c.heading else {}),
                "url": url,
                "title": titles.get(url, ""),
            },
            embedding=v,
            created_at=stamp + timedelta(microseconds=i),
        )
        for i, ((url, c), v) in enumerate(zip(all_chunks, vectors, strict=True))
    )

    merged = {u: m for u, m in old_pages.items() if u not in removed}
    for p in pages:
        merged[p.url] = {
            "hash": p.content_hash,
            "title": p.title,
            "chunks": len(prepared.get(p.url, [])) or old_pages.get(p.url, {}).get("chunks", 0),
            "fetched_at": stamp.isoformat(),
        }
    db.flush()  # autoflush is off: make the new chunks visible to the count below
    total_chunks = db.scalar(select(func.count(Chunk.id)).where(Chunk.source_id == source.id)) or 0
    report_dict = report.to_dict()
    report_dict.update(
        changed=len(changed), removed=len(removed), unchanged=len(pages) - len(changed)
    )
    source.status = SourceStatus.ready.value
    source.error = None
    source.last_synced_at = stamp
    _set(
        source,
        pages=merged,
        page_count=len(merged),
        chunk_count=total_chunks,
        report=report_dict,
        last_attempt_at=stamp.isoformat(),
    )
    db.commit()
    invalidate_tenant_index(source.tenant_id)
    log.info("Crawled %s: %d changed, %d removed", cfg["url"], len(changed), len(removed))


def due_sources(db: Session, now: datetime | None = None) -> list[uuid.UUID]:
    """Website sources (all tenants) that should be crawled now."""
    now = now or datetime.now(UTC)
    due: list[uuid.UUID] = []
    for s in db.scalars(
        select(KnowledgeSource).where(KnowledgeSource.type == SourceType.website.value)
    ):
        cfg = s.config or {}
        if s.status == SourceStatus.pending.value:
            due.append(s.id)
        elif s.status == SourceStatus.processing.value:
            if not is_crawling(s, now):  # crashed worker: recover after 2 h
                due.append(s.id)
        elif s.status == SourceStatus.failed.value:
            last = _parse(cfg.get("last_attempt_at"))
            if last is None or now - last >= RETRY_AFTER_FAILURE:
                due.append(s.id)
        elif s.status == SourceStatus.ready.value:
            hours = cfg.get("refresh_hours", 24)
            last = _aware(s.last_synced_at)
            if hours > 0 and (last is None or now - last >= timedelta(hours=hours)):
                due.append(s.id)
    return due
