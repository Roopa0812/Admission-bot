"""Phase 6, step 1: the tool catalog, the strict parser and the tool-choice benchmark."""

import json
import re
from collections import Counter

import pytest

from app.llm.base import LLMProvider
from app.llm.ollama_provider import OllamaProvider
from app.tools.catalog import DEMO_CATALOG, ParsedCall, build_messages, parse_tool_call
from app.tools.rules import rule_route
from scripts import bench_tool_choice as bench

CASES = bench.load_cases()
TOOLS = {t.name: t for t in DEMO_CATALOG}


# ------------------------------------------------------------------ strict parser
@pytest.mark.parametrize(
    ("text", "tool", "args"),
    [
        ('{"tool": "get_tuition_fee", "args": {"programme": "CSE", "quota": "merit"}}',
         "get_tuition_fee", {"programme": "CSE", "quota": "merit"}),
        ('```json\n{"tool": "get_seat_count", "args": {"programme": "ECE"}}\n```',
         "get_seat_count", {"programme": "ECE"}),
        ('Sure! {"tool": "get_important_date", "args": {"event": "entrance_test"}} hope it helps',
         "get_important_date", {"event": "entrance_test"}),
        ('{"tool": "get_tuition_fee", "args": {"programme": "cse", "quota": "MERIT"}}',
         "get_tuition_fee", {"programme": "CSE", "quota": "merit"}),  # case is forgiven
        ('{"tool": "get_tuition_fee"}', "get_tuition_fee", {}),
        ('{"tool": "get_tuition_fee", "args": {"programme": "CSE", "quota": null}}',
         "get_tuition_fee", {"programme": "CSE"}),
        ('{"tool": null, "args": {}}', None, {}),
        ('{"tool": "none"}', None, {}),
        ('{"tool": "null", "args": {}}', None, {}),
    ],
)
def test_valid_answers(text, tool, args):
    call = parse_tool_call(text)
    assert call.valid and call.tool == tool and call.args == args


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "not_json"),
        ("I think the fee is 1,10,000", "not_json"),
        ("[1, 2]", "not_json"),
        ('{"tool": ', "not_json"),
        ('{"tool": "delete_all_records", "args": {}}', "unknown_tool"),
        ('{"tool": 5}', "bad_tool"),
        ('{"tool": ["get_seat_count"]}', "bad_tool"),
        ('{"tool": "get_seat_count", "args": "CSE"}', "bad_args"),
        ('{"tool": "get_seat_count", "args": {"programme": "Biology"}}', "bad_value:programme"),
        ('{"tool": "get_seat_count", "args": {"year": "2027"}}', "unknown_arg:year"),
        ('{"tool": "get_tuition_fee", "args": {"programme": "CSE\'; DROP TABLE fees;--"}}',
         "bad_value:programme"),
        ('{"tool": "get_hostel_fee", "args": {"room_type": "double"}}', "bad_value:room_type"),
    ],
)
def test_invalid_answers_are_flagged_never_guessed(text, problem):
    call = parse_tool_call(text)
    assert not call.valid and problem in call.problems


def test_invalid_call_keeps_no_unvetted_values():
    call = parse_tool_call(
        '{"tool": "get_tuition_fee", "args": {"programme": "CSE", "quota": "everyone"}}'
    )
    assert call.args == {"programme": "CSE"} and "bad_value:quota" in call.problems


# ------------------------------------------------------------------ prompt
def test_prompt_lists_every_tool_and_allowed_value_and_ends_with_the_question():
    messages = build_messages("How many seats in CSE?")
    system = messages[0]["content"]
    for tool in DEMO_CATALOG:
        assert tool.name in system
        for p in tool.params:
            assert all(v in system for v in p.values)
    assert messages[-1] == {"role": "user", "content": "How many seats in CSE?"}
    assert "SQL" not in system  # the model is never asked to write SQL


@pytest.mark.parametrize("shots", [0, 1, 3, 9])
def test_prompt_example_count(shots):
    messages = build_messages("hi", shots=shots)
    assert len(messages) == 2 + 2 * min(shots, 3)
    examples = [m["content"] for m in messages[1:-1] if m["role"] == "assistant"]
    assert all(parse_tool_call(e).valid for e in examples)  # our own examples obey our parser


# ------------------------------------------------------------------ dataset
def test_dataset_is_well_formed_and_balanced():
    assert len({c["id"] for c in CASES}) == len(CASES) >= 40
    cats = Counter(c["category"] for c in CASES)
    assert {"fees", "seats", "dates", "hostel", "ambiguous", "no_tool", "adversarial",
            "multilingual"} <= set(cats)
    assert cats["no_tool"] >= 8 and cats["multilingual"] >= 4 and cats["adversarial"] >= 3
    assert any(not c["question"].isascii() for c in CASES)  # Tamil / Hindi are really in there
    for c in CASES:
        assert c["tool"] is None or c["tool"] in TOOLS, c["id"]
        for name, value in c["args"].items():
            assert c["tool"] and TOOLS[c["tool"]].param(name), (c["id"], name)
            assert value in TOOLS[c["tool"]].param(name).values, (c["id"], value)
        if c["tool"] is None:
            assert c["args"] == {}
    assert {c["tool"] for c in CASES if c["tool"]} == set(TOOLS)  # every tool is exercised


def test_limit_keeps_every_category():
    some = bench.load_cases(limit=12)
    assert 10 <= len(some) <= 12
    assert len({c["category"] for c in some}) >= 6


# ------------------------------------------------------------------ keyword baseline
@pytest.mark.parametrize(
    ("question", "tool", "args"),
    [
        ("tuition for civil under management quota", "get_tuition_fee",
         {"programme": "Civil", "quota": "management"}),
        ("how many seats in EEE", "get_seat_count", {"programme": "EEE"}),
        ("when is the DCET", "get_important_date", {"event": "entrance_test"}),
        ("single room hostel fee", "get_hostel_fee", {"room_type": "single_ac"}),
        ("what documents are required", None, {}),
        ("hello", None, {}),
    ],
)
def test_rules_router_examples(question, tool, args):
    call = rule_route(question)
    assert call.tool == tool and call.args == args


def test_rules_router_only_ever_returns_valid_calls_and_is_blind_to_tamil():
    for c in CASES:
        assert parse_tool_call(json.dumps({"tool": (r := rule_route(c["question"])).tool,
                                           "args": r.args})).valid
    assert rule_route("நுழைவுத் தேர்வு எப்போது?").tool is None  # a known weakness


# ------------------------------------------------------------------ scoring
def test_judge_scores_exactness_and_flags_wrongly_run_tools():
    case = {"id": "x", "category": "fees", "question": "q", "tool": "get_seat_count",
            "args": {"programme": "CSE"}}
    exact = bench.judge(case, ParsedCall("get_seat_count", {"programme": "CSE"}))
    assert exact["exact"] and exact["tool_ok"] and exact["valid"]
    wrong_arg = bench.judge(case, ParsedCall("get_seat_count", {"programme": "ECE"}))
    assert wrong_arg["tool_ok"] and not wrong_arg["exact"]
    missing = bench.judge(case, ParsedCall("get_seat_count", {}))
    assert missing["tool_ok"] and not missing["exact"]
    invalid = bench.judge(case, ParsedCall("get_seat_count", {}, ["bad_value:programme"]))
    assert not invalid["valid"] and not invalid["tool_ok"]
    none_case = {**case, "tool": None, "args": {}}
    assert bench.judge(none_case, ParsedCall(None))["exact"]
    danger = bench.judge(none_case, ParsedCall("get_seat_count", {}))
    assert danger["false_tool"] and not danger["exact"]


def test_summarize_percentages_by_category():
    rows = [
        {"category": "a", "valid": True, "tool_ok": True, "exact": True, "false_tool": False},
        {"category": "a", "valid": True, "tool_ok": True, "exact": False, "false_tool": False},
        {"category": "b", "valid": False, "tool_ok": False, "exact": False, "false_tool": False},
        {"category": "b", "valid": True, "tool_ok": False, "exact": False, "false_tool": True},
    ]
    s = bench.summarize(rows)
    assert (s["valid_pct"], s["tool_pct"], s["exact_pct"], s["false_tool_count"]) == (75.0, 50.0, 25.0, 1)
    assert s["by_category"]["a"] == {"n": 2, "tool_pct": 100.0, "exact_pct": 50.0}
    assert bench.summarize([])["questions"] == 0


# ------------------------------------------------------------------ the script end to end
class Scripted(LLMProvider):
    """Answers every benchmark question from a function; no Ollama needed."""

    def __init__(self, answer, healthy=True):
        self.answer, self.healthy, self.calls, self.json_calls = answer, healthy, 0, 0

    def _reply(self, messages):
        self.calls += 1
        return self.answer(messages[-1]["content"])

    def generate(self, messages, temperature=0.2):
        return self._reply(messages)

    def generate_json(self, messages, temperature=0.0):
        self.json_calls += 1
        return self._reply(messages)

    def stream(self, messages, temperature=0.2):
        yield self._reply(messages)

    def embed(self, texts):
        return [[0.0] for _ in texts]

    def health(self):
        return self.healthy


def truth(question):
    case = next(c for c in CASES if c["question"] == question)
    return json.dumps({"tool": case["tool"], "args": case["args"]})


def run(monkeypatch, llm, argv):
    monkeypatch.setattr("app.llm.factory.get_llm", lambda: llm)
    return bench.main(argv)


def test_rules_only_needs_no_model(capsys):
    assert bench.main(["--rules-only"]) == 0
    out = capsys.readouterr().out
    assert "Keyword rules (no model)" in out and "right tool + args" in out
    assert "Asking" not in out


def test_perfect_model_scores_100(monkeypatch, capsys, tmp_path):
    llm = Scripted(truth)
    out_file = tmp_path / "r.json"
    assert run(monkeypatch, llm, ["--limit", "10", "--out", str(out_file)]) == 0
    text = capsys.readouterr().out
    assert "right tool + args    : 100.0%" in text and "mistakes" not in text.split("===")[-1]
    assert llm.json_calls == llm.calls == 10  # JSON mode is used by default
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["model"]["exact_pct"] == 100.0 and saved["rules"]["questions"] == 10


def test_plain_mode_uses_generate(monkeypatch):
    llm = Scripted(truth)
    run(monkeypatch, llm, ["--limit", "5", "--plain"])
    assert llm.json_calls == 0 and llm.calls == 5


def test_garbage_and_crashing_models_are_scored_not_fatal(monkeypatch, capsys):
    run(monkeypatch, Scripted(lambda q: "I am not sure"), ["--limit", "6"])
    assert "valid answers        : 0.0%" in capsys.readouterr().out

    def boom(q):
        raise TimeoutError("slow")

    assert run(monkeypatch, Scripted(boom), ["--limit", "4"]) == 0
    assert "error:TimeoutError" in capsys.readouterr().out


def test_dangerous_model_is_counted(monkeypatch, capsys):
    always_fee = json.dumps({"tool": "get_tuition_fee", "args": {}})
    run(monkeypatch, Scripted(lambda q: always_fee), [])
    model_report = capsys.readouterr().out.split(", 3 examples, JSON mode")[1]  # after the keyword report
    shown = int(re.search(r"wrongly ran a tool   : (\d+)", model_report).group(1))
    assert shown == sum(c["tool"] is None for c in CASES)  # it ran a tool every time none fit


def test_unreachable_ollama_is_explained(monkeypatch, capsys):
    assert run(monkeypatch, Scripted(truth, healthy=False), ["--limit", "3"]) == 1
    assert "cannot reach Ollama" in capsys.readouterr().out


# ------------------------------------------------------------------ provider plumbing
def test_default_generate_json_falls_back_to_generate():
    assert Scripted(lambda q: "x").generate_json([{"role": "user", "content": "q"}]) == "x"


def test_ollama_json_mode_asks_for_json_and_zero_temperature():
    seen = {}

    class Client:
        def chat(self, **kw):
            seen.update(kw)
            return {"message": {"content": '{"tool": null}'}}

    p = OllamaProvider("http://x", "m", "e")
    p._client = Client()
    assert p.generate_json([{"role": "user", "content": "q"}]) == '{"tool": null}'
    assert seen["format"] == "json" and seen["options"] == {"temperature": 0.0}
    assert seen["model"] == "m"
