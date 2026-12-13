"""Which topic is a question about? (Phase 10, analytics)

Plain keyword rules in English and Hindi, no model. The FIRST matching topic wins, so the order
below matters: "hostel fee" is hostel, "scholarship on the fee" is scholarships, "last date to
apply" is dates. It is a good guide for the dashboard, not an exact label.
"""

import re

OTHER = "other"

# (topic, label, English words (matched at word starts), Hindi words (matched anywhere))
_RULES: tuple[tuple[str, str, str, str], ...] = (
    (
        "scholarships",
        "Scholarships",
        r"scholarships?|financial aid|financial assistance|education loan|\bloans?\b|"
        r"waiver|freeship",
        r"छात्रवृत्ति|स्कॉलरशिप|स्कालरशिप|लोन|ऋण",
    ),
    (
        "hostel",
        "Hostel",
        r"hostels?|dorm\w*|residence|accommodation|mess\b|\bwarden",
        r"हॉस्टल|हास्टल|छात्रावास|रहने",
    ),
    (
        "dates",
        "Dates",
        r"last date|deadline|due date|\bdates?\b|schedule|when (?:do|does|is|are|will)|"
        r"counsell?ing|\bopens?\b|\bcloses?\b|start of",
        r"तारीख|तिथि|कब|समय-सीमा|डेडलाइन",
    ),
    (
        "fees",
        "Fees",
        r"fees?\b|tuition|cost|charges?|price|how much|payment|installments?|refund",
        r"फीस|फ़ीस|शुल्क|खर्च",
    ),
    (
        "eligibility",
        "Eligibility",
        r"eligib\w*|qualif\w*|criteria|requirements?|minimum (?:age|marks|percentage)|"
        r"cut-?off|percentage|\d+\s?%|age limit|\bmarks\b|entrance",
        r"पात्रता|योग्यता|आयु|उम्र|प्रतिशत|अंक|कटऑफ",
    ),
    (
        "how_to_apply",
        "How to apply",
        r"\bapply\b|application|admission process|how to join|register|registration|"
        r"documents? (?:needed|required)|\bform\b|\bsign ?up\b",
        r"आवेदन|अप्लाई|प्रवेश प्रक्रिया|एडमिशन|दाखिला|पंजीकरण|रजिस्ट्रेशन",
    ),
    (
        "placements",
        "Placements",
        r"placements?|packages?|recruit\w*|salary|salaries|\bjobs?\b|internships?|career",
        r"प्लेसमेंट|नौकरी|पैकेज|वेतन|इंटर्नशिप",
    ),
    (
        "programmes",
        "Programmes",
        r"programmes?|programs?|courses?|branch\w*|b\.?\s?tech|\bmba\b|\bbba\b|\bbca\b|\bllb\b|"
        r"\bdegree|\bseats?\b|intake|specialisation|specialization|curriculum|syllabus|faculty",
        r"पाठ्यक्रम|कोर्स|सीट|ब्रांच|डिग्री|विषय",
    ),
)

TOPICS: tuple[tuple[str, str], ...] = (
    *((key, label) for key, label, _, _ in _RULES),
    (OTHER, "Other"),
)
LABELS = dict(TOPICS)

_COMPILED = tuple(
    (key, re.compile(rf"(?:\b(?:{en})|{hi})", re.IGNORECASE)) for key, _, en, hi in _RULES
)


def topic_of(question: str) -> str:
    """The topic key of one question; 'other' when no rule matches."""
    text = (question or "").lower()
    for key, pattern in _COMPILED:
        if pattern.search(text):
            return key
    return OTHER
