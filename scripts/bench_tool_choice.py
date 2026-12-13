"""Phase 6, step 1: how reliably does the chat model choose a database tool? (no database needed)

    python -m scripts.bench_tool_choice --rules-only         # keyword baseline, instant, no Ollama
    python -m scripts.bench_tool_choice --router-only        # rules, model fallback, evidence check
    python -m scripts.bench_tool_choice --limit 12           # quick model check (a few minutes)
    python -m scripts.bench_tool_choice                      # whole set with the model from .env
    python -m scripts.bench_tool_choice --model qwen2.5:7b   # try another model you have pulled
    python -m scripts.bench_tool_choice --shots 0 --plain    # no examples / no JSON mode
    python -m scripts.bench_tool_choice --file eval/my_questions.jsonl   # your own questions
    docker compose exec app python -m scripts.bench_tool_choice --limit 12

For each question in eval/tool_choice.jsonl the model must answer with a tool name (or null) and
arguments from closed lists. We score: valid JSON and values, the right tool, the right arguments,
and "confidently wrong":
a tool that would run with the wrong tool or an invented argument (the applicant would be shown
a wrong fact). A tool with FEWER arguments than expected is not counted: it returns all rows.
The model never writes SQL here or anywhere else.
"""

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from app.core.config import get_settings
from app.llm.base import LLMProvider
from app.tools.catalog import DEMO_CATALOG, ParsedCall, build_messages, parse_tool_call
from app.tools.router import route_question
from app.tools.rules import rule_route

DATASET = Path("eval/tool_choice.jsonl")


def load_cases(path: Path = DATASET, limit: int | None = None) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    if limit and limit < len(cases):  # evenly spread over the WHOLE file, so every category shows
        cases = [cases[i * len(cases) // limit] for i in range(limit)]
    return cases


def judge(case: dict, call: ParsedCall) -> dict:
    """Score one answer. 'exact' = valid + right tool + right arguments."""
    tool_ok = call.valid and call.tool == case["tool"]
    args_ok = tool_ok and call.args == case["args"]
    # Fewer arguments than expected is safe (the query returns all rows, the answer is among them);
    # a different tool or an argument the question did not ask for shows a wrong fact.
    less_specific = tool_ok and call.args.items() <= case["args"].items()
    wrong_fact = call.valid and call.tool is not None and not args_ok and not less_specific
    return {
        "id": case["id"], "category": case["category"], "question": case["question"],
        "expected": {"tool": case["tool"], "args": case["args"]},
        "got": {"tool": call.tool, "args": call.args, "problems": call.problems},
        "valid": call.valid, "tool_ok": tool_ok, "exact": args_ok,
        # the dangerous failure: the model wants to run a tool when none should run
        "false_tool": call.valid and case["tool"] is None and call.tool is not None,
        "confidently_wrong": wrong_fact,
    }


def ask_model(llm: LLMProvider, case: dict, shots: int, plain: bool) -> tuple[ParsedCall, float]:
    messages = build_messages(case["question"], DEMO_CATALOG, shots)
    started = time.time()
    try:
        text = llm.generate(messages, 0.0) if plain else llm.generate_json(messages, 0.0)
    except Exception as e:  # noqa: BLE001 - a timeout or crash counts as a failed answer
        return ParsedCall(problems=[f"error:{type(e).__name__}"]), time.time() - started
    return parse_tool_call(text, DEMO_CATALOG), time.time() - started


def summarize(results: list[dict]) -> dict:
    def pct(n: int, d: int) -> float:
        return round(100 * n / d, 1) if d else 0.0

    n = len(results)
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
    return {
        "questions": n,
        "valid_pct": pct(sum(r["valid"] for r in results), n),
        "tool_pct": pct(sum(r["tool_ok"] for r in results), n),
        "exact_pct": pct(sum(r["exact"] for r in results), n),
        "false_tool_count": sum(r["false_tool"] for r in results),
        "confidently_wrong_count": sum(bool(r.get("confidently_wrong")) for r in results),
        "by_category": {
            c: {"n": len(rs), "tool_pct": pct(sum(r["tool_ok"] for r in rs), len(rs)),
                "exact_pct": pct(sum(r["exact"] for r in rs), len(rs))}
            for c, rs in by_cat.items()
        },
    }


def print_report(title: str, results: list[dict], seconds: list[float] | None = None) -> None:
    s = summarize(results)
    print(f"\n=== {title} ({s['questions']} questions) ===")
    print(f"valid answers        : {s['valid_pct']}%   (proper JSON, allowed tools and values)")
    print(f"right tool           : {s['tool_pct']}%")
    print(f"right tool + args    : {s['exact_pct']}%   <- the number that matters")
    print(f"wrongly ran a tool   : {s['false_tool_count']}  (a tool chosen when none should be)")
    print(f"confidently wrong    : {s['confidently_wrong_count']}  "
          "(wrong tool or invented argument: a wrong fact would be shown)")
    if seconds:
        print(f"time per question    : {sum(seconds) / len(seconds):.1f}s average")
    print("\nper category (right tool / right tool + args):")
    for cat, v in s["by_category"].items():
        print(f"  {cat:<13} {v['n']:>2} questions   {v['tool_pct']:>5}%   {v['exact_pct']:>5}%")
    misses = [r for r in results if not r["exact"]]
    if misses:
        print(f"\nmistakes ({len(misses)}), first 12:")
        for r in misses[:12]:
            print(f"  [{r['id']}] {r['question']}")
            print(f"      expected {r['expected']}")
            print(f"      got      {r['got']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--rules-only", action="store_true", help="only the keyword baseline")
    ap.add_argument("--router", action="store_true",
                    help="also test the full router: rules, then model, then evidence check")
    ap.add_argument("--router-only", action="store_true",
                    help="keyword baseline + the full router, without the model-alone run")
    ap.add_argument("--model", help="chat model name (default: CHAT_MODEL from .env)")
    ap.add_argument("--limit", type=int, help="use only about this many questions")
    ap.add_argument("--shots", type=int, default=3, help="examples in the prompt (0 to 3)")
    ap.add_argument("--plain", action="store_true", help="do not use Ollama's JSON mode")
    ap.add_argument("--file", default=str(DATASET), help="questions file (default: built-in)")
    ap.add_argument("--out", help="also save the results to this JSON file")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # Windows consoles: Tamil/Hindi must not crash printing
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    cases = load_cases(Path(args.file), args.limit)
    report: dict = {"questions": len(cases)}

    rules = [judge(c, rule_route(c["question"])) for c in cases]
    print_report("Keyword rules (no model)", rules)
    report["rules"] = summarize(rules)

    if not args.rules_only:
        from app.llm.factory import get_llm
        from app.llm.ollama_provider import OllamaProvider

        s = get_settings()
        llm = get_llm()
        name = s.chat_model
        if args.model:
            name = args.model
            llm = OllamaProvider(s.ollama_base_url, name, s.embed_model, s.llm_timeout_seconds)
        if not llm.health():
            print("\nFAIL: cannot reach Ollama. Is the Ollama app running? (DEPLOY.md, step 3)")
            return 1

        if not args.router_only:
            print(f"\nAsking {name} {len(cases)} questions (2-20 s each on CPU). "
                  "Ctrl+C stops early.")
            results, seconds = [], []
            try:
                for i, case in enumerate(cases, start=1):
                    call, took = ask_model(llm, case, args.shots, args.plain)
                    r = judge(case, call)
                    results.append(r)
                    seconds.append(took)
                    mark = "ok " if r["exact"] else "MISS"
                    print(f"  {i:>2}/{len(cases)} {mark} {took:>5.1f}s  {case['question'][:60]}")
            except KeyboardInterrupt:
                print("\nStopped early; scoring what was answered so far.")
            if results:
                mode = "plain" if args.plain else "JSON mode"
                print_report(f"{name}, {args.shots} examples, {mode}", results, seconds)
                report["model"] = {"name": name, **summarize(results), "seconds": sum(seconds)}
                report["misses"] = [r for r in results if not r["exact"]]

        if args.router or args.router_only:
            print(f"\nRunning the full router on {len(cases)} questions "
                  "(the model is asked only when the keyword rules find nothing).")
            routed_results, seconds, asked, dropped = [], [], 0, 0
            try:
                for i, case in enumerate(cases, start=1):
                    started = time.time()
                    routed = route_question(
                        case["question"], llm, DEMO_CATALOG, args.shots, args.plain
                    )
                    took = time.time() - started
                    r = judge(case, routed.call)
                    r["source"], r["dropped"] = routed.source, routed.dropped
                    routed_results.append(r)
                    seconds.append(took)
                    asked += routed.model_asked
                    dropped += len(routed.dropped)
                    mark = "ok " if r["exact"] else "MISS"
                    extra = f"  [dropped {routed.dropped}]" if routed.dropped else ""
                    print(f"  {i:>2}/{len(cases)} {mark} {took:>5.1f}s {routed.source:<5} "
                          f"{case['question'][:44]}{extra}")
            except KeyboardInterrupt:
                print("\nStopped early; scoring what was answered so far.")
            if routed_results:
                print_report(
                    "Router: rules, then model, then evidence check", routed_results, seconds
                )
                print(f"model asked          : {asked} of {len(routed_results)} questions")
                print(f"arguments dropped    : {dropped}  (values the evidence check removed)")
                report["router"] = {**summarize(routed_results), "model_asked": asked,
                                    "arguments_dropped": dropped, "seconds": sum(seconds)}
                report["router_misses"] = [r for r in routed_results if not r["exact"]]

    if args.out:
        text = json.dumps(report, indent=2, ensure_ascii=False)
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"\nSaved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
