"""Document ingestion: validate -> store -> parse -> chunk -> embed -> save chunks.

Split into two steps so uploads return instantly and the slow part (embedding on CPU) can run
in the background:
    create_source_from_upload()  fast; validates, dedups, saves the file, creates a 'pending' source
    process_source()             slow; parse + chunk + embed, then marks the source ready/failed
"""

import hashlib
import logging
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Chunk, KnowledgeSource, SourceStatus, SourceType, Tenant
from app.db.tenancy import tenant_select
from app.llm.base import LLMProvider
from app.rag.chunking import chunk_pages
from app.rag.parsers import SUPPORTED_EXTENSIONS, ParseError, parse_file, validate_signature

log = logging.getLogger(__name__)


class UploadError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def safe_filename(name: str) -> str:
    # Strip any directory part, whether the client used / or \\ (behaves the same on every OS).
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^\w.\- ]+", "_", name).strip(" .")
    return name[:150] or "upload"


def create_source_from_upload(
    db: Session, tenant: Tenant, filename: str, data: bytes, settings: Settings
) -> KnowledgeSource:
    filename = safe_filename(filename)
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UploadError(
            f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
            415,
        )
    if not data:
        raise UploadError("The uploaded file is empty.", 400)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise UploadError(f"File is larger than {settings.max_upload_mb} MB.", 413)
    try:
        validate_signature(ext, data)
    except ParseError as e:
        raise UploadError(str(e), 415) from e

    digest = hashlib.sha256(data).hexdigest()
    existing = db.scalars(
        tenant_select(KnowledgeSource, tenant.id).where(
            KnowledgeSource.type == SourceType.document.value,
            KnowledgeSource.config["sha256"].as_string() == digest,
        )
    ).first()
    if existing is not None:
        raise UploadError(f"This exact file was already uploaded as '{existing.name}'.", 409)

    source = KnowledgeSource(
        tenant_id=tenant.id,
        type=SourceType.document.value,
        name=filename,
        status=SourceStatus.pending.value,
        config={"sha256": digest, "size_bytes": len(data), "extension": ext},
    )
    db.add(source)
    db.flush()  # assigns source.id

    path = Path(settings.upload_dir) / str(tenant.id) / f"{source.id}{ext}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    source.config = {**source.config, "stored_path": str(path)}
    db.commit()
    return source


def embed_texts(llm: LLMProvider, texts: list[str], settings: Settings) -> list[list[float]]:
    """Embed texts in batches and check the result has the size the database expects."""
    vectors: list[list[float]] = []
    for i in range(0, len(texts), settings.embed_batch_size):
        vectors.extend(llm.embed(texts[i : i + settings.embed_batch_size]))
    if len(vectors) != len(texts):
        raise RuntimeError("Embedding service returned an unexpected number of vectors.")
    if vectors and len(vectors[0]) != settings.embed_dim:
        raise RuntimeError(
            f"Embedding dimension is {len(vectors[0])} but the database expects "
            f"{settings.embed_dim}. Check EMBED_MODEL."
        )
    return vectors


def process_source(
    session_factory: Callable[[], Session],
    llm: LLMProvider,
    settings: Settings,
    source_id: uuid.UUID,
) -> None:
    """Parse, chunk, embed and store one source.

    Never raises: failures are recorded on the source (status=failed, error=...).
    """
    with session_factory() as db:
        source = db.get(KnowledgeSource, source_id)
        if source is None:
            return
        source.status = SourceStatus.processing.value
        source.error = None
        db.commit()

        try:
            path = Path(source.config["stored_path"])
            pages = parse_file(source.name, path.read_bytes())
            chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
            if not chunks:
                raise ParseError("No usable text was found in this file.")

            vectors = embed_texts(llm, [c.embed_text for c in chunks], settings)

            db.execute(delete(Chunk).where(Chunk.source_id == source.id))  # safe re-processing
            db.add_all(
                Chunk(
                    tenant_id=source.tenant_id,
                    source_id=source.id,
                    chunk_index=i,
                    content=c.content,
                    page=c.page,
                    meta={"heading": c.heading} if c.heading else {},
                    embedding=v,
                )
                for i, (c, v) in enumerate(zip(chunks, vectors, strict=True))
            )
            source.status = SourceStatus.ready.value
            source.last_synced_at = datetime.now(UTC)
            source.config = {**source.config, "chunk_count": len(chunks), "page_count": len(pages)}
            db.commit()
            log.info("Ingested %s: %d chunks", source.name, len(chunks))
        except ParseError as e:
            db.rollback()
            _mark_failed(db, source_id, str(e))
        except Exception as e:  # noqa: BLE001 - background job: record, don't crash
            db.rollback()
            log.exception("Ingestion failed for source %s", source_id)
            _mark_failed(db, source_id, f"Processing failed: {e}")


def _mark_failed(db: Session, source_id: uuid.UUID, message: str) -> None:
    source = db.get(KnowledgeSource, source_id)
    if source is not None:
        source.status = SourceStatus.failed.value
        source.error = message[:1000]
        db.commit()


def delete_source(db: Session, tenant: Tenant, source_id: uuid.UUID) -> bool:
    source = db.scalars(
        tenant_select(KnowledgeSource, tenant.id).where(KnowledgeSource.id == source_id)
    ).first()
    if source is None:
        return False
    stored = source.config.get("stored_path")
    db.execute(delete(Chunk).where(Chunk.source_id == source.id, Chunk.tenant_id == tenant.id))
    db.delete(source)
    db.commit()
    if stored:
        Path(stored).unlink(missing_ok=True)
    return True


def list_sources(db: Session, tenant: Tenant) -> list[KnowledgeSource]:
    return list(
        db.scalars(
            select(KnowledgeSource)
            .where(KnowledgeSource.tenant_id == tenant.id)
            .order_by(KnowledgeSource.created_at.desc())
        )
    )
