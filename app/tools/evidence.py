"""The evidence check: a model may only fill in an argument the QUESTION itself supports.

Why: a small model sometimes invents an optional argument. "What is the tuition fee for NRI
students?" came back with programme=ECE, and a Tamil hostel question with room_type=single_ac. Both
are valid values from the closed list, so the strict parser accepts them, and the applicant would
be shown a confident, wrong fee. Here every argument must be backed by the question's own words
(the value or one of its aliases, in English, Hinglish, Hindi or Tamil); an argument without
evidence is DROPPED, never guessed.

Dropping is the safe direction. A tool called with a missing argument means "all rows" (for
example every room type), so the right answer is still in what the applicant sees.
"""

from app.tools.catalog import DEMO_CATALOG, ParamSpec, ParsedCall, ToolSpec
from app.tools.textmatch import has_word, norm


def aliases_for(param: ParamSpec, value: str) -> tuple[str, ...]:
    """Every way the value may appear in a question (lower case)."""
    table = dict(param.aliases)
    own = (value.lower(), value.lower().replace("_", " "))
    return tuple(dict.fromkeys(own + tuple(a.lower() for a in table.get(value, ()))))


def supported(question: str, param: ParamSpec, value: str) -> bool:
    text = norm(question)
    for alias in aliases_for(param, value):
        alias = norm(alias)
        if alias.isascii():
            if has_word(text, alias):
                return True
        elif alias in text:  # Tamil / Hindi: no spaces or boundaries to rely on
            return True
    return False


def apply_evidence(
    question: str, call: ParsedCall, catalog: tuple[ToolSpec, ...] = DEMO_CATALOG
) -> tuple[ParsedCall, dict[str, str]]:
    """Return the call without unsupported arguments, and what was dropped."""
    if call.tool is None or not call.valid:
        return call, {}
    spec = next((t for t in catalog if t.name == call.tool), None)
    kept: dict[str, str] = {}
    dropped: dict[str, str] = {}
    for name, value in call.args.items():
        param = spec.param(name) if spec else None
        if param is not None and supported(question, param, value):
            kept[name] = value
        else:
            dropped[name] = value
    return ParsedCall(tool=call.tool, args=kept), dropped
