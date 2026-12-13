"""Questions that need no search and no model (Phase 10, step 1).

"I want to talk to someone" shows the existing Talk to a person button straight away. The reply is
a fixed text, the answer is marked escalate, and the chat page then draws the button that already
calls /escalate. Nothing is retrieved, so it also works when the model is busy or down.
"""

import re

from app.db.models import Tenant
from app.services.answering import Answer
from app.services.language import HINDI

REASON = "user_requested_human"

_PEOPLE = (
    "person|human|someone|somebody|people|staff|agent|counsell?or|advis[eo]r|"
    "representative|executive"
)
_WHO = rf"(?:a |an |the |your )?(?:real |live |human )?(?:{_PEOPLE})"
_ENGLISH = re.compile(
    rf"\b(?:talk|speak|chat|connect|transfer|put me through)\s+(?:to|with|me to|me with)\s+{_WHO}\b"
    r"|\b(?:need|want|get|give me)\s+(?:a |an )?(?:real |live )?(?:human|person|agent)\b"
    r"|\b(?:human|live|real)\s+(?:agent|person|being|support)\b"
    r"|\bcall me back\b",
    re.IGNORECASE,
)
_HINDI = re.compile(
    r"किसी\s*(?:व्यक्ति|इंसान|इन्सान|से)\s*(?:से\s*)?बात"
    r"|(?:इंसान|इन्सान|व्यक्ति|काउंसलर|काउन्सलर|स्टाफ)\s*से\s*बात"
    r"|(?:असली|वास्तविक)\s*(?:इंसान|इन्सान|व्यक्ति)"
)

MAX_CHARS = 200  # a short request; a long message that merely contains the phrase is a question


def wants_human(text: str) -> bool:
    text = (text or "").strip()
    if not text or len(text) > MAX_CHARS:
        return False
    return bool(_ENGLISH.search(text) or _HINDI.search(text))


def handoff_answer(tenant: Tenant, lang: str) -> Answer:
    email = (tenant.settings or {}).get("escalation_email")
    if lang == HINDI:
        text = (
            "ज़रूर, मैं आपको प्रवेश टीम से जोड़ सकता हूँ। नीचे दिए गए \"Talk to a person\" बटन से "
            "अपना नाम और फ़ोन नंबर या ईमेल भेजें, टीम आपसे संपर्क करेगी।"
        )
        if email:
            text += f" आप सीधे {email} पर भी लिख सकते हैं।"
    else:
        text = (
            "Sure, I can connect you with the admissions team. Use the \"Talk to a person\" button "
            "below to leave your name and a phone number or email, and they will contact you."
        )
        if email:
            text += f" You can also write to them directly at {email}."
    return Answer(text=text, escalate=True, reason=REASON, top_score=1.0, keyword_coverage=1.0)
