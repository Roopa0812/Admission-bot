"""Ingest every supported file in a folder into a tenant's knowledge base.

    python -m scripts.ingest_folder
    python -m scripts.ingest_folder --tenant demo-college --path data/institutions/demo_college

Safe to re-run: files that were already ingested are skipped.
"""

import argparse
import logging
import time
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import KnowledgeSource, Tenant
from app.db.session import SessionLocal
from app.llm.factory import get_llm
from app.rag.parsers import SUPPORTED_EXTENSIONS
from app.services import ingestion


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="demo-college")
    parser.add_argument("--path", default="data/institutions/demo_college")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    settings, llm = get_settings(), get_llm()
    folder = Path(args.path)
    files = sorted(
        f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        print(f"No supported files found in {folder}")
        return 1

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant))
        if tenant is None:
            print(f"Tenant '{args.tenant}' not found. Run: python -m scripts.seed_demo")
            return 1

        for f in files:
            try:
                source = ingestion.create_source_from_upload(
                    db, tenant, f.name, f.read_bytes(), settings
                )
            except ingestion.UploadError as e:
                print(f"  skip   {f.name}: {e}")
                continue
            t = time.time()
            ingestion.process_source(SessionLocal, llm, settings, source.id)
            db.refresh(source)
            if source.status == "ready":
                n = source.config.get("chunk_count")
                print(f"  ok     {f.name}: {n} chunks ({time.time() - t:.1f}s)")
            else:
                print(f"  FAILED {f.name}: {source.error}")

        total = db.scalars(
            select(KnowledgeSource).where(KnowledgeSource.tenant_id == tenant.id)
        ).all()
        print(f"\nKnowledge base now has {len(total)} sources.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
