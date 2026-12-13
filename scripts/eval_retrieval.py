"""Measure retrieval and answer quality on eval/questions.jsonl.

    python -m scripts.eval_retrieval              # retrieval only (fast, ~30 s)
    python -m scripts.eval_retrieval --answers    # also run the LLM on every question (slow)
    python -m scripts.eval_retrieval --tenant demo-college --k 5

Retrieval: for each answerable question, at what rank does a chunk containing the expected
text appear? Compares vector-only, keyword-only and hybrid.
Gate sweep: shows which min_vector_score would wrongly refuse answerable questions and which
would correctly refuse unanswerable ones, so the threshold is chosen from data.
"""

import argparse
import json
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Tenant
from app.db.session import SessionLocal
from app.llm.factory import get_llm
from app.rag.retriever import Hit, hybrid_search, keyword_search, vector_search
from app.services.answering import answer_question, keyword_coverage

QUESTIONS = Path("eval/questions.jsonl")


def load_questions() -> list[dict]:
    return [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line]


def first_hit_rank(hits: list[Hit], expect_texts: list[str]) -> int | None:
    """1-based rank of the first hit containing any expected text, else None."""
    wanted = [t.lower() for t in expect_texts]
    for rank, h in enumerate(hits, start=1):
        text = f"{h.heading or ''}\n{h.content}".lower()
        if any(w in text for w in wanted):
            return rank
    return None


def check_answer(q: dict, answer_text: str, escalated: bool) -> tuple[bool, str]:
    low = answer_text.lower()
    if not q["answerable"]:
        return (escalated, "should have declined and escalated" if not escalated else "")
    if escalated:
        return (False, "declined to answer but the answer IS in the documents")
    missing = [s for s in q["expect_answer_all"] if s.lower() not in low]
    if missing:
        return (False, f"answer is missing: {missing}")
    if q["expect_answer_any"] and not any(s.lower() in low for s in q["expect_answer_any"]):
        return (False, f"answer mentions none of: {q['expect_answer_any']}")
    return (True, "")


def is_refused(gate: tuple, min_vector: float, min_coverage: float) -> bool:
    """Would the confidence gate refuse (skip the LLM) for gate = (id, top_cosine, coverage)?"""
    return gate[1] < min_vector and gate[2] < min_coverage


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tenant", default="demo-college")
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--answers", action="store_true", help="also generate and grade answers")
    args = parser.parse_args()

    settings, llm = get_settings(), get_llm()
    questions = load_questions()
    answerable = [q for q in questions if q["answerable"]]
    unanswerable = [q for q in questions if not q["answerable"]]

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant))
        if tenant is None:
            print(f"Tenant '{args.tenant}' not found.")
            return 1

        def run(mode: str, query: str) -> list[Hit]:
            if mode == "vector":
                return vector_search(db, llm, tenant.id, query, args.k)
            if mode == "keyword":
                return keyword_search(db, tenant.id, query, args.k)
            return hybrid_search(
                db, llm, tenant.id, query, args.k, settings.retrieval_candidates, settings.rrf_k
            )

        print(f"\nRETRIEVAL on {len(answerable)} answerable questions (k={args.k})")
        print(f"{'mode':9s} {'hit@1':>6s} {'hit@3':>6s} {'hit@5':>6s} {'MRR':>6s}")
        misses: dict[str, list[str]] = {}
        for mode in ("vector", "keyword", "hybrid"):
            ranks = [first_hit_rank(run(mode, q["question"]), q["expect_text"]) for q in answerable]
            n = len(ranks)
            h = [sum(1 for r in ranks if r is not None and r <= c) / n for c in (1, 3, 5)]
            mrr = sum(1 / r for r in ranks if r) / n
            print(f"{mode:9s} {h[0]:6.0%} {h[1]:6.0%} {h[2]:6.0%} {mrr:6.2f}")
            misses[mode] = [
                f"{q['id']} (rank {r})"
                for q, r in zip(answerable, ranks, strict=True)
                if r is None or r > 3
            ]
        for mode in ("vector", "hybrid"):
            if misses[mode]:
                print(f"  {mode} outside top-3: {', '.join(misses[mode])}")

        # --- Gate calibration: what the confidence gate sees for each question
        def gate_inputs(q: dict) -> tuple[float, float]:
            hits = run("hybrid", q["question"])
            return max((h.score for h in hits), default=0.0), keyword_coverage(q["question"], hits)

        ans_g = [(q["id"], *gate_inputs(q)) for q in answerable]
        un_g = [(q["id"], *gate_inputs(q)) for q in unanswerable]
        print("\nTOP COSINE SCORE seen by the gate (hybrid top-5)")
        lo = min(g[1] for g in ans_g)
        med = sorted(g[1] for g in ans_g)[len(ans_g) // 2]
        print(f"  answerable   : min {lo:.3f}  median {med:.3f}")
        print(f"  unanswerable : max {max(g[1] for g in un_g):.3f}")
        print(f"\nGATE SWEEP (current min_keyword_coverage={settings.min_keyword_coverage})")
        print(
            f"{'min_vector_score':>17s} {'answerable refused':>20s} {'unanswerable refused':>22s}"
        )
        for t in [0.30, 0.35, 0.40, 0.42, 0.44, 0.46, 0.48, 0.50, 0.55]:
            cov = settings.min_keyword_coverage
            bad = sum(1 for g in ans_g if is_refused(g, t, cov))
            good = sum(1 for g in un_g if is_refused(g, t, cov))
            mark = "  <- current" if abs(t - settings.min_vector_score) < 1e-9 else ""
            print(f"{t:17.2f} {bad:>14d}/{len(ans_g):<5d} {good:>16d}/{len(un_g):<5d}{mark}")
        print("  (want: answerable refused = 0, unanswerable refused as high as possible;")
        print("   the LLM's NOT_FOUND rule catches the rest.)")

        if args.answers:
            print(f"\nANSWERS ({len(questions)} questions, this takes a few minutes on CPU)")
            passed = 0
            for q in questions:
                a = answer_question(db, llm, settings, tenant, q["question"])
                ok, why = check_answer(q, a.text, a.escalate)
                passed += ok
                print(f"{'PASS' if ok else 'FAIL'}  {q['id']}")
                if not ok:
                    print(f"      Q: {q['question']}\n      A: {a.text[:300]!r}\n      why: {why}")
            print(f"\nAnswer accuracy: {passed}/{len(questions)} = {passed / len(questions):.0%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
