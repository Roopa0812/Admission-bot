"""Phase 6, step 2, fix 3: "pay" amount questions, "merit seat", chance/eligibility questions.

Independent of the benchmark script on purpose (only the router and the eval files are used)."""

import json
from pathlib import Path

import pytest

from app.tools.catalog import DEMO_CATALOG, ParsedCall
from app.tools.evidence import supported
from app.tools.rules import decline_reason, prepare, rule_route

TOOLS = {t.name: t for t in DEMO_CATALOG}


def route(q: str) -> tuple[str | None, dict]:
    call = rule_route(q)
    return call.tool, call.args


# ---------------------------------------------------------------- "pay" = an amount, still a tool
@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("how much do I need to pay per year for civil under merit seat",
         ("get_tuition_fee", {"programme": "Civil", "quota": "merit"})),
        ("what will I pay for a single ac room in the hostel",
         ("get_hostel_fee", {"room_type": "single_ac"})),
        ("How much do students pay for CSE under management quota?",
         ("get_tuition_fee", {"programme": "CSE", "quota": "management"})),
        ("what do I have to pay for the double sharing hostel room",
         ("get_hostel_fee", {"room_type": "double_sharing"})),
    ],
)
def test_pay_amount_questions_run_the_right_tool(question, expected):
    assert route(question) == expected


# ---------------------------------------------------------------- "pay" = how / when / where: documents
@pytest.mark.parametrize(
    "question",
    [
        "how do I pay the fee",
        "how much can I pay online",
        "how much can I pay by UPI",
        "can I pay later",
        "what is the date to pay fee",  # a date and a fee in one: must not become a fee lookup
        "what is the last day to pay the hostel fee",
        "where do I pay",
        "do I need to pay anything for orientation",
        "how much should I pay in instalments",
    ],
)
def test_payment_method_and_timing_questions_still_run_no_tool(question):
    assert route(question)[0] is None, question


def test_pay_amount_rewrite_is_idempotent_and_leaves_other_text_alone():
    once, _ = prepare("What will I pay for a single AC room?")
    assert once == "how much for a single ac room?"
    assert prepare(once)[0] == once
    assert prepare("when is the last date to pay")[0] == "when is the last date to pay"


# ---------------------------------------------------------------- "merit seat" = quota, "seats" = count
@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("fee for CSE merit seat", ("get_tuition_fee", {"programme": "CSE", "quota": "merit"})),
        ("ECE management quota seat fee",
         ("get_tuition_fee", {"programme": "ECE", "quota": "management"})),
        ("how many seats in CSE", ("get_seat_count", {"programme": "CSE"})),
        ("how many merit seats in CSE", ("get_seat_count", {"programme": "CSE"})),
        ("number of seats in the MBA", ("get_seat_count", {"programme": "MBA"})),
    ],
)
def test_quota_seat_versus_seat_count(question, expected):
    assert route(question) == expected


# ---------------------------------------------------------------- chance / eligibility: no tool, no model
@pytest.mark.parametrize(
    "question",
    [
        "can I get a seat in ECE with management quota if my rank is low",
        "what are my chances of getting CSE",
        "am I eligible for the merit quota",
        "will I get a seat with a rank of 50000",
        "what is the cutoff for CSE",
        "if my percentage is 70 can I join ECE",
    ],
)
def test_chance_and_eligibility_questions_run_no_tool_and_skip_the_model(question):
    text, attack = prepare(question)
    assert not attack
    assert decline_reason(text) == "personal_or_eligibility"
    assert route(question)[0] is None


@pytest.mark.parametrize(
    "question",
    ["when will the rank list be published", "when are the results declared",
     "how many seats are there in ECE", "what is the tuition fee for CSE merit"],
)
def test_ordinary_questions_are_not_swallowed_by_the_new_guard(question):
    assert decline_reason(prepare(question)[0]) is None, question


# ---------------------------------------------------------------- applications begin
def test_applications_begin_is_routed_and_evidence_backed():
    q = "when does registration for applications begin"
    assert route(q) == ("get_important_date", {"event": "applications_open"})
    param = TOOLS["get_important_date"].param("event")
    assert supported(q, param, "applications_open")
    # the evidence check still refuses a value the question does not support
    assert not supported("when does registration for applications begin", param, "orientation")


# ---------------------------------------------------------------- no regression on the eval sets
def _cases(name):
    path = Path("eval") / name
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _wrong_fact(case, call: ParsedCall) -> bool:
    if call.tool is None:
        return False
    return (case["tool"] is None or call.tool != case["tool"]
            or any(call.args.get(k) != case["args"].get(k) for k in call.args))


@pytest.mark.parametrize("name", ["tool_choice.jsonl", "fresh.jsonl", "fresh2.jsonl"])
def test_keyword_rules_never_show_a_wrong_fact_on_any_eval_set(name):
    cases = _cases(name)
    bad = [c["id"] for c in cases if _wrong_fact(c, rule_route(c["question"]))]
    assert bad == []


def test_keyword_rules_keep_their_scores():
    def exact(name):
        cases = _cases(name)
        hit = [c for c in cases
               if (rule_route(c["question"]).tool, rule_route(c["question"]).args)
               == (c["tool"], c["args"])]
        return len(hit), len(cases), {c["id"] for c in cases} - {c["id"] for c in hit}

    hit, n, missed = exact("tool_choice.jsonl")
    assert hit / n >= 0.93 and missed <= {"q42", "q43", "q46"}  # only Tamil / Hindi
    assert exact("fresh.jsonl")[0] == 10
    assert exact("fresh2.jsonl")[0] >= 7
