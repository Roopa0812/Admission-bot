"""Ask the full RAG pipeline a question from the command line.

python -m scripts.ask "What is the refund if I withdraw on 20 July?"
python -m scripts.ask "What is the average placement package?" --show-context
"""

import argparse
import time

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Tenant
from app.db.session import SessionLocal
from app.llm.factory import get_llm
from app.services.answering import answer_question, build_messages


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--tenant", default="demo-college")
    parser.add_argument("--show-context", action="store_true", help="print the retrieved passages")
    args = parser.parse_args()

    settings, llm = get_settings(), get_llm()
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant))
        if tenant is None:
            print(f"Tenant '{args.tenant}' not found.")
            return 1
        t = time.time()
        a = answer_question(db, llm, settings, tenant, args.question)
        elapsed = time.time() - t

        if args.show_context:
            print("=== PROMPT SENT TO MODEL ===")
            for m in build_messages(tenant, args.question, a.hits):
                print(f"[{m['role']}]\n{m['content']}\n")
            print("=== END PROMPT ===\n")

    print(f"Q: {args.question}\n")
    print(f"A: {a.text}\n")
    if a.citations:
        print("Sources:")
        for c in a.citations:
            sec = f" > {c.heading}" if c.heading else ""
            print(f"  [{c.n}] {c.source_name}{sec}")
    print(
        f"\nescalate={a.escalate} reason={a.reason} top_cosine={a.top_score:.3f} "
        f"keyword_coverage={a.keyword_coverage:.2f}  ({elapsed:.1f}s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
