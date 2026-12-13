"""Try retrieval from the command line.

python -m scripts.search "what is the hostel fee for a double room"
python -m scripts.search "do I need a migration certificate" --mode vector
python -m scripts.search "documents needed" -k 3 --mode keyword
"""

import argparse

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Tenant
from app.db.session import SessionLocal
from app.llm.factory import get_llm
from app.rag.retriever import hybrid_search, keyword_search, vector_search


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("--tenant", default="demo-college")
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--mode", choices=["hybrid", "vector", "keyword"], default="hybrid")
    args = parser.parse_args()
    s = get_settings()

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant))
        if tenant is None:
            print(f"Tenant '{args.tenant}' not found.")
            return 1
        if args.mode == "vector":
            hits = vector_search(db, get_llm(), tenant.id, args.query, args.k)
        elif args.mode == "keyword":
            hits = keyword_search(db, tenant.id, args.query, args.k)
        else:
            hits = hybrid_search(
                db, get_llm(), tenant.id, args.query, args.k, s.retrieval_candidates, s.rrf_k
            )

    if not hits:
        print("No results. Did you run: python -m scripts.ingest_folder ?")
        return 1
    print(f"mode={args.mode}")
    for i, h in enumerate(hits, 1):
        where = f"{h.source_name}" + (f" p.{h.page}" if h.page else "")
        print(f"\n#{i}  cosine={h.score:.3f}  bm25={h.bm25:.2f}  [{where}]")
        if h.heading:
            print(f"    section: {h.heading}")
        print("    " + h.content[:300].replace("\n", "\n    "))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
