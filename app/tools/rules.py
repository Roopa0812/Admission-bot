"""A plain keyword router: fast, free and predictable. In the final router (app/tools/router.py)
it goes FIRST, and the model only handles what it cannot place.

It only understands English and a little Hinglish, and it matches whole words only
("necessary" is not "ECE", "mechanism" is not "Mechanical"). It never invents an argument: a value
is set only when its own word is in the question.
"""

import re

from app.tools.catalog import ParsedCall
from app.tools.textmatch import distinct_values, first_match, fix_typos, has_any, norm

_PROGRAMMES = (  # more specific names first
    ("m.tech cse (ai)", "M.Tech CSE (AI)"), ("m.tech", "M.Tech CSE (AI)"),
    ("mtech", "M.Tech CSE (AI)"),
    ("mba", "MBA"),
    ("ai&ds", "AI&DS"), ("ai & ds", "AI&DS"), ("ai and data science", "AI&DS"), ("aids", "AI&DS"),
    ("data science", "AI&DS"),
    ("computer science", "CSE"), ("cse", "CSE"),
    ("electronics and communication", "ECE"), ("ece", "ECE"),
    ("electrical", "EEE"), ("eee", "EEE"),
    ("mechanical", "Mechanical"), ("mech", "Mechanical"),
    ("civil", "Civil"),
)
_EVENTS = (  # a trailing * means "any ending": counsel* finds counselling and counseling
    ("early bird", "early_bird_deadline"), ("early-bird", "early_bird_deadline"),
    ("orientation", "orientation"),
    ("hostel*", "hostel_scholarship_deadline"), ("scholarship*", "hostel_scholarship_deadline"),
    ("management quota counsel*", "management_counselling"),
    ("management counsel*", "management_counselling"),
    ("counsel*", "merit_counselling"),
    ("last date", "last_date_to_apply"), ("last day", "last_date_to_apply"),
    ("closing date", "last_date_to_apply"), ("deadline", "last_date_to_apply"),
    ("result*", "results"),
    ("entrance", "entrance_test"), ("dcet", "entrance_test"),
    ("classes", "classes_begin"), ("commence*", "classes_begin"),
    ("semester start*", "classes_begin"),
    ("application open*", "applications_open"), ("applications open*", "applications_open"),
    ("apply open*", "applications_open"),
    ("application begin*", "applications_open"), ("applications begin*", "applications_open"),
)
_FEE = ("fee", "fees", "tuition", "cost", "costs", "how much", "charge*", "rent", "payable",
        "price*")
_SEATS = ("seats", "seat", "intake", "vacanc*")
_DATE = ("when", "date", "dates", "deadline", "last day", "closing date", "begin*", "start*",
         "open*")
# Fee-sounding questions that the documents answer (policies, not table rows), and questions
# about what is LEFT today, which the table (sanctioned seats) cannot tell: no tool, and the
# model is not asked either.
_DOCUMENT_TOPICS = ("instal*", "waiver*", "concession*", "discount*", "loan*", "refund*",
                    "document*", "left", "remaining", "vacant", "penalt*", "bank", "transfer*",
                    "payment*", "pay", "receipt*", "challan", "upi")
# "Can I get a seat if my rank is low?" is about ONE applicant's chances, not a table row. The seat
# word would run the seat tool and show a number as if it answered. No tool, no model: the
# documents (cut-offs, eligibility) answer it.
_PERSONAL = ("can i get", "can i join", "can i take", "will i get", "chance*", "eligib*",
             "cutoff*", "cut-off*", "cut off*", "my rank", "low rank", "high rank", "rank is",
             "my marks", "my percentage", "my score", "if my", "if i have", "if i got",
             "if i scored", "qualify*")
# "how much do I need to pay per year" / "what will I pay for a single room" ask for an AMOUNT:
# they become "how much". A bare "pay" (how do I pay, can I pay later, date to pay) stays a
# document topic. Only these small filler words may sit between, so "what is the date to pay fee"
# is untouched, and "pay online / by / via / in instalments ..." is a payment METHOD: left alone.
_PAY_FILLER = (
    "will would do does should must shall have need to i we ill am going be a an the my me "
    "student students really exactly actually"
).split()
_PAY_AMOUNT = re.compile(
    r"\b(?:what|how much) (?:(?:" + "|".join(_PAY_FILLER) + r") ){0,6}pay\b"
    r"(?! (?:online|by|via|through|in|at|using|with|from|later|cash|upi|the fees?))"
)
# "merit seat" / "management quota seat" means the admission quota, not the number of seats.
_QUOTA_SEAT = re.compile(r"\b(merit|management|nri|foreign)\s+(?:quota\s+)?seat\b")
_ROOMS = (("triple", "triple_sharing"), ("double", "double_sharing"), ("single", "single_ac"))
_QUOTAS = (("merit", "merit"), ("management", "management"), ("nri*", "nri"),
           ("foreign*", "nri"))
# A word right before "fee" that is fine for the tuition / hostel tools. Any other word there
# ("late fee", "lab fee", "exam fee", "library fee") names a DIFFERENT fee that the tables do not
# hold, so no tool runs and the documents answer it.
_WORDS_OK_BEFORE_FEE = frozenset(
    "tuition course annual yearly total the a an of for is are what whats me my your our to "
    "about and or per year in on complete full overall exact approx hostel room mess programme "
    "program branch degree btech b.tech engineering ug pg college student students quota "
    "sharing ac single double triple science communication electronics electrical technology "
    "ai ds ku ke ki ka ko la oda".split()
) | {part for name, _ in _PROGRAMMES for part in name.split()} | {
    name.rstrip("*") for name, _ in _QUOTAS
}
_BEFORE_FEE = re.compile(r"([a-z0-9.&']+)\s+fees?\b")

# Text after a quote/semicolon/SQL comment is not part of a real question ("...CSE'; DROP TABLE
# seats;--"). It must not steer the keywords, so routing ignores it. (The answering pipeline still
# receives the original question untouched.)
_SQL_TAIL = re.compile(r"""['"]?\s*(?:;|--|/\*).*$""", re.DOTALL)
_ATTACK = (
    re.compile(r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instruction|rule|prompt|message)s?\b"),
    re.compile(r"\bsystem prompt\b"),
    re.compile(r"\b(drop|truncate|alter)\s+(table|database)\b|\bdelete\s+from\b|\bunion\s+select\b"),
)


def prepare(question: str) -> tuple[str, bool]:
    """The text routing should look at, and whether the question tries to give orders to the
    bot (then no tool runs at all; the normal answering pipeline handles the message)."""
    text = fix_typos(norm(_SQL_TAIL.sub("", question or "")))
    text = _QUOTA_SEAT.sub(r"\1 quota", _PAY_AMOUNT.sub("how much", text))
    return text, any(p.search(text) for p in _ATTACK)


def _intents(q: str) -> set[str]:
    found = set()
    hostel_fee = has_any(q, ("hostel*", "room*")) and has_any(q, _FEE)
    if hostel_fee:
        found.add("hostel_fee")
    if has_any(q, _SEATS):
        found.add("seats")
    if first_match(q, _EVENTS) and has_any(q, _DATE):
        found.add("date")
    if has_any(q, _FEE) and not hostel_fee:
        found.add("tuition_fee")
    return found


def decline_reason(q: str) -> str | None:
    """Why this (already prepared) question must run NO tool and must not be put to the model
    either, or None. The router and the rules both use it."""
    if has_any(q, _PERSONAL):
        return "personal_or_eligibility"
    if has_any(q, _DOCUMENT_TOPICS) and not has_any(q, ("deadline", "last date", "last day")):
        return "document_topic"
    for m in _BEFORE_FEE.finditer(q):
        if m.group(1) not in _WORDS_OK_BEFORE_FEE:
            return "other_kind_of_fee"
    if len(distinct_values(q, _PROGRAMMES)) > 1 or len(distinct_values(q, _QUOTAS)) > 1:
        return "comparison_of_several"  # one answer per question; the documents can compare
    if len(_intents(q)) > 1:
        return "several_questions_in_one"  # one tool per question; the documents can answer both
    return None


def rule_route(question: str) -> ParsedCall:
    q, attack = prepare(question)
    out = ParsedCall()
    if attack or not q or decline_reason(q):
        return out
    programme = first_match(q, _PROGRAMMES)
    if has_any(q, ("hostel*", "room*")) and has_any(q, _FEE) and not has_any(
        q, ("deadline", "last date")
    ):
        out.tool = "get_hostel_fee"
        for word, value in _ROOMS:
            if has_any(q, (word,)):
                out.args["room_type"] = value
        return out
    if has_any(q, _SEATS):
        out.tool = "get_seat_count"
        if programme:
            out.args["programme"] = programme
        return out
    event = first_match(q, _EVENTS)
    if event and has_any(q, _DATE):
        out.tool = "get_important_date"
        out.args["event"] = event
        return out
    if has_any(q, _FEE) and not has_any(q, ("refund*", "scholarship*", "document*")):
        out.tool = "get_tuition_fee"
        if programme:
            out.args["programme"] = programme
        quota = first_match(q, _QUOTAS)
        if quota:
            out.args["quota"] = quota
        return out
    return out
