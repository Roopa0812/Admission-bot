"""The tool router (Phase 6, step 2): decide which approved database tool, if any, answers a
question. The model never writes SQL and never has the last word.

Order of play
  1. Guard    a question that tries to give the bot orders ("ignore all previous instructions",
              SQL fragments) gets NO tool. The normal answering pipeline still sees the message.
  2. Rules    first they may DECLINE: fee-sounding policy questions (instalments, waiver, refund),
              "seats left" and two questions in one. No tool, and the model is not asked.
              Then whole-word keyword rules (app/tools/rules.py): instant, never invent an argument.
  3. Model    only when the rules found nothing: llama3.2:3b picks a tool as JSON (~2 s). Needed
              for Tamil / Hindi questions the rules cannot read.
  4. Validate the strict parser (app/tools/catalog.py): unknown tool, unknown argument or a value
              outside the closed list = no tool.
  5. Evidence an argument the model proposed is dropped unless the question really contains it
              (app/tools/evidence.py).
Anything unclear ends as "no tool", and the chat falls back to the documents. A missing argument
means "all rows" when the query runs (step 3), never a guess.
"""

from dataclasses import dataclass, field

from app.llm.base import LLMProvider
from app.tools.catalog import DEMO_CATALOG, ParsedCall, ToolSpec, build_messages, parse_tool_call
from app.tools.evidence import apply_evidence
from app.tools.rules import decline_reason, prepare, rule_route


@dataclass
class Routed:
    call: ParsedCall = field(default_factory=ParsedCall)  # tool None = answer from the documents
    source: str = "none"  # "rules" | "model" | "guard" | "none"
    model_asked: bool = False
    dropped: dict[str, str] = field(default_factory=dict)  # arguments the evidence check removed
    note: str | None = None  # why nothing ran, e.g. "model_error:TimeoutError" (never the question)


def route_question(
    question: str,
    llm: LLMProvider | None = None,
    catalog: tuple[ToolSpec, ...] = DEMO_CATALOG,
    shots: int = 3,
    plain: bool = False,
) -> Routed:
    text, attack = prepare(question)
    if not text:
        return Routed(note="empty")
    if attack:
        return Routed(source="guard", note="instruction_or_sql_in_question")

    reason = decline_reason(text)
    if reason:
        return Routed(source="rules", note=reason)  # documents answer it; the model is not asked

    by_rules = rule_route(question)
    if by_rules.tool is not None:
        return Routed(call=by_rules, source="rules")
    if llm is None:
        return Routed(note="rules_found_nothing")

    # Ask the model about the cleaned text, so an injected tail cannot steer it either.
    try:
        messages = build_messages(text, catalog, shots)
        raw = llm.generate(messages, 0.0) if plain else llm.generate_json(messages, 0.0)
    except Exception as e:  # noqa: BLE001 - a slow or crashed model must never break the chat
        return Routed(model_asked=True, note=f"model_error:{type(e).__name__}")

    call = parse_tool_call(raw, catalog)
    if not call.valid:
        return Routed(model_asked=True, note="invalid:" + ",".join(call.problems))
    if call.tool is None:
        return Routed(model_asked=True, source="model")
    call, dropped = apply_evidence(text, call, catalog)
    return Routed(call=call, source="model", model_asked=True, dropped=dropped)
