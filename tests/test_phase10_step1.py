"""Phase 10, step 1: Hindi by script, fixed Hindi templates, the Hindi fallback, the citation
repair and the "I want to talk to someone" shortcut. All of it runs on SQLite with a fake model."""

import re
import uuid
from datetime import date

import pytest

from app.db.models import Tenant
from app.rag.retriever import Hit
from app.services import chat
from app.services.answering import (
    LANGUAGE_REMINDER,
    REPLY_LANGUAGE,
    Prepared,
    _accept,
    _citations,
    _pick_passages,
    build_messages,
    fallback_message,
    generate_answer,
    stream_answer,
)
from app.services.language import detect_language
from app.services.shortcuts import MAX_CHARS, REASON, handoff_answer, wants_human
from app.tools.executor import ToolResult
from app.tools.format import format_result
from app.tools.format_hi import date_text as date_text_hi
from tests.conftest import FakeLLM
from tests.test_public_chat_api import chat as post_chat
from tests.test_public_chat_api import site as site  # noqa: F401  (fixture)
from tests.test_public_chat_api import sse_events, url

HINDI_FEE = "बी.टेक सीएसई की फीस कितनी है?"
HINDI_ONLY_OFFTOPIC = "क्वांटम भौतिकी के सिद्धांत समझाइए"


def make_hit(heading, content, source="doc.md"):
    return Hit(uuid.uuid4(), uuid.uuid4(), source, None, heading, content, 0.7)


def tenant(**cfg):
    return Tenant(slug="x", name="X University", site_key="k", settings=cfg)


# ------------------------------------------------------------------------------ language by script
@pytest.mark.parametrize(
    "text",
    [
        HINDI_FEE,
        "हॉस्टल की फीस बताइए",
        "फीस",  # three Devanagari letters is enough
        "B.Tech CSE की फीस कितनी है",  # a Hindi sentence with an English course name
        "मुझे आवेदन कैसे करना है?",
    ],
)
def test_hindi_script_is_hindi(text):
    assert detect_language(text) == "hi"


@pytest.mark.parametrize(
    "text",
    [
        "What is the B.Tech CS fee?",
        "",
        "   ",
        "fees kitni hai hostel ki",  # Hindi in English letters stays English
        "விடுதி கட்டணம் எவ்வளவு?",  # Tamil stays English
        "what is फीस",  # more English letters than Hindi ones
        "१२३ ।",  # Devanagari digits and danda are not letters
        "हा",  # too short to be sure
    ],
)
def test_everything_else_is_english(text):
    assert detect_language(text) == "en"


def test_none_is_english():
    assert detect_language(None) == "en"  # type: ignore[arg-type]


# --------------------------------------------------------------------------- fixed Hindi templates
def fee(rows):
    return ToolResult("get_tuition_fee", {}, rows)


def seats(rows):
    return ToolResult("get_seat_count", {}, rows)


def when(starts, ends=None, label="DCE Entrance Test (DCET)"):
    return ToolResult(
        "get_important_date", {}, [{"label": label, "starts_on": starts, "ends_on": ends}]
    )


def hostel(rows):
    return ToolResult("get_hostel_fee", {}, rows)


CSE_MERIT = {"programme": "CSE", "quota": "merit", "amount": 110000, "currency": "INR"}
CSE_NRI = {"programme": "CSE", "quota": "nri", "amount": 6000, "currency": "USD"}
MBA = {"programme": "MBA", "quota": "all", "amount": 120000, "currency": "INR"}
ROOM = {"room_type": "single_ac", "amount": 145000, "currency": "INR", "includes": "mess"}
ROOM2 = {"room_type": "double_sharing", "amount": 105000, "currency": "INR", "includes": None}

HINDI_CASES = [
    (fee([CSE_MERIT]), "CSE (मेरिट कोटा) की ट्यूशन फीस प्रति वर्ष ₹1,10,000 है। [1]"),
    (fee([MBA]), "MBA की ट्यूशन फीस प्रति वर्ष ₹1,20,000 है, सभी कोटा के लिए समान। [1]"),
    (
        fee([CSE_MERIT, CSE_NRI]),
        "CSE की प्रति वर्ष ट्यूशन फीस:\n- मेरिट कोटा: ₹1,10,000\n"
        "- एनआरआई / विदेशी नागरिक कोटा: USD 6,000 [1]",
    ),
    (seats([{"programme": "ECE", "seats": 120}]), "ECE में कुल 120 सीटें हैं। [1]"),
    (
        seats([{"programme": "ECE", "seats": 120}, {"programme": "CSE", "seats": 180}]),
        "प्रोग्राम के अनुसार सीटें:\n- ECE: 120\n- CSE: 180 [1]",
    ),
    (when(date(2027, 5, 16)), "DCE Entrance Test (DCET): 16 मई 2027। [1]"),
    (when(date(2027, 6, 8), date(2027, 6, 12)), "DCE Entrance Test (DCET): 8 से 12 जून 2027। [1]"),
    (
        when(date(2027, 6, 30), date(2027, 7, 2)),
        "DCE Entrance Test (DCET): 30 जून से 2 जुलाई 2027। [1]",
    ),
    (
        hostel([ROOM]),
        "एसी वाला सिंगल रूम के लिए हॉस्टल फीस प्रति वर्ष ₹1,45,000 है, जिसमें mess शामिल है। [1]",
    ),
    (
        hostel([ROOM, ROOM2]),
        "प्रति वर्ष हॉस्टल फीस:\n"
        "- एसी वाला सिंगल रूम: प्रति वर्ष ₹1,45,000, जिसमें mess शामिल है\n"
        "- डबल शेयरिंग: प्रति वर्ष ₹1,05,000 [1]",
    ),
]


@pytest.mark.parametrize("result, expected", HINDI_CASES)
def test_hindi_templates_are_exact(result, expected):
    assert format_result(result, "hi").text == expected


@pytest.mark.parametrize("result, _expected", HINDI_CASES)
def test_hindi_answer_has_exactly_the_numbers_of_the_english_one(result, _expected):
    """The point of templates: a Hindi answer can never carry a number the English one lacks."""
    numbers = lambda t: re.findall(r"\d+(?:,\d+)*", t)  # noqa: E731
    hi, en = format_result(result, "hi"), format_result(result, "en")
    assert numbers(hi.text) == numbers(en.text)
    assert hi.heading != en.heading and hi.text.endswith(" [1]")


def test_other_languages_get_the_english_templates():
    r = fee([CSE_MERIT])
    english = "The tuition fee for CSE (merit quota) is ₹1,10,000 per year. [1]"
    assert format_result(r).text == english
    assert format_result(r, "en").text == english
    assert format_result(r, "ta").text == english


def test_hindi_with_no_rows_is_still_no_answer():
    assert format_result(fee([]), "hi") is None
    assert format_result(ToolResult("no_such_tool", {}, [{"x": 1}]), "hi") is None


def test_hindi_dates_use_hindi_month_names():
    assert date_text_hi(date(2027, 1, 5)) == "5 जनवरी 2027"
    assert date_text_hi(date(2027, 12, 31)) == "31 दिसंबर 2027"
    assert date_text_hi(date(2027, 6, 8), date(2027, 6, 8)) == "8 जून 2027"


# ------------------------------------------------------------------------------ Hindi fallback
def test_hindi_fallback_with_and_without_an_email():
    with_mail = fallback_message(tenant(escalation_email="adm@x.test"), "hi")
    assert "adm@x.test" in with_mail and detect_language(with_mail) == "hi"
    assert detect_language(fallback_message(tenant(), "hi")) == "hi"
    assert fallback_message(tenant()).startswith("I couldn't find that")  # English is the default
    assert fallback_message(tenant(), "ta").startswith("I couldn't find that")


def prepared(question, refuse=False, hits=None):
    from app.services.language import detect_language as lang_of

    return Prepared(question, question, hits or [], 0.0, 0.0, refuse, lang_of(question))


def test_nothing_found_in_hindi_gets_the_hindi_fallback_without_calling_the_model():
    llm = FakeLLM()
    a = generate_answer(llm, None, tenant(), prepared(HINDI_ONLY_OFFTOPIC, refuse=True))
    assert detect_language(a.text) == "hi" and a.escalate and a.reason == "no_relevant_context"
    assert llm.calls == 0


def test_model_saying_not_found_in_hindi_gets_the_hindi_fallback(settings):
    hits = [make_hit("Fees", "The fee is 1,10,000.")]
    llm = FakeLLM(reply="NOT_FOUND")
    a = generate_answer(llm, settings, tenant(), prepared(HINDI_FEE, hits=hits))
    assert detect_language(a.text) == "hi" and a.reason == "model_declined"


def test_streamed_hindi_decline_is_hindi_too(settings):
    events = list(stream_answer(FakeLLM(), settings, tenant(), prepared(HINDI_ONLY_OFFTOPIC, True)))
    assert detect_language(events[0][1]) == "hi" and events[-1][1].escalate


def test_english_question_still_gets_the_english_fallback(settings):
    a = generate_answer(FakeLLM(), settings, tenant(), prepared("quantum physics", refuse=True))
    assert a.text.startswith("I couldn't find that")


def test_the_model_is_told_which_language_to_use():
    hits = [make_hit("Fees", "The fee is 1,10,000.")]
    system = lambda lang: build_messages(tenant(), "q", hits, None, lang)[0]["content"]  # noqa: E731
    assert REPLY_LANGUAGE["hi"] in system("hi") and "Reply in English." not in system("hi")
    assert "Reply in English." in system("en")
    assert "Reply in English." in system("ta")  # Tamil questions are answered in English
    assert "Reply in English." in build_messages(tenant(), "q", hits)[0]["content"]


# ----------------------------------------------------------------------------- citation repair
APPLY = make_hit(
    "How to apply",
    "To apply visit the application portal. Register on the portal, fill the application, "
    "upload the documents and submit the application with the fee.",
    "apply.txt",
)
FEE = make_hit("Application fee", "The application fee is Rs. 500.", "corrections.txt")
STEPS = (
    "To apply, visit the application portal and register. Fill the application, upload the "
    "documents and submit the application with the fee."
)


def shown(text, hits):
    return [c.source_name for c in _citations(text, hits)]


def test_a_mark_pointing_at_a_weak_passage_is_moved_to_the_one_that_matches():
    """The 'How do I apply?' bug: the model wrote [1] for everything, [1] was the fee passage."""
    assert shown(f"{STEPS} [1]", [FEE, APPLY]) == ["apply.txt"]


def test_the_marks_in_the_text_are_renumbered_with_the_citation():
    text, used = _pick_passages(f"{STEPS} [1]", [FEE, APPLY])
    assert used == [2] and text.endswith("[2]") and "[1]" not in text


def test_accepting_an_answer_applies_the_repair_to_text_and_sources():
    a = _accept(f"{STEPS} [1]", prepared("how do i apply", hits=[FEE, APPLY]))
    assert a.text.endswith("[2]") and [c.n for c in a.citations] == [2]


def test_a_correct_mark_is_left_alone():
    assert shown(f"{STEPS} [2]", [FEE, APPLY]) == ["apply.txt"]
    text, used = _pick_passages("The application fee is Rs. 500 [1].", [FEE, APPLY])
    assert used == [1] and text.endswith("[1].")


def test_a_small_difference_does_not_move_the_mark():
    near = make_hit("Apply", "register and upload documents")
    text, used = _pick_passages("You register [1]. Then upload documents.", [near, APPLY])
    assert used == [1] and "[1]" in text  # overlap gap is below the switch rule


def test_several_valid_marks_are_kept_when_one_of_them_matches():
    text, used = _pick_passages(f"{STEPS} [1][2]", [FEE, APPLY])
    assert used == [1, 2]


def test_no_hits_means_no_citation():
    assert _citations("anything [1]", []) == []


# --------------------------------------------------------------------- "talk to someone" shortcut
@pytest.mark.parametrize(
    "text",
    [
        "I want to talk to someone",
        "i want to talk to a person",
        "Can I speak to a human?",
        "please connect me to a counsellor",
        "talk to an advisor",
        "I need a human",
        "can i get a real person",
        "live agent please",
        "Can someone call me back",
        "मुझे किसी से बात करनी है",
        "मुझे किसी व्यक्ति से बात करनी है",
        "मैं इंसान से बात करना चाहता हूँ",
        "काउंसलर से बात कराइए",
        "मुझे असली व्यक्ति चाहिए",
    ],
)
def test_talk_to_someone_phrases(text):
    assert wants_human(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "What is the B.Tech CS fee?",
        "How do I contact the admissions office?",
        "Who is the Dean of Law?",
        "Is there a person who can help with the education loan paperwork? " + "x" * MAX_CHARS,
        "human resources department",
        "talk about hostel life",
        HINDI_FEE,
    ],
)
def test_normal_questions_are_not_a_handoff(text):
    assert not wants_human(text)


def test_handoff_answer_asks_for_the_button_in_both_languages():
    en = handoff_answer(tenant(escalation_email="adm@x.test"), "en")
    hi = handoff_answer(tenant(), "hi")
    assert en.escalate and en.reason == REASON and "adm@x.test" in en.text
    assert hi.escalate and hi.reason == REASON and detect_language(hi.text) == "hi"
    assert "Talk to a person" in en.text and "Talk to a person" in hi.text
    assert en.citations == [] and hi.citations == []


def test_chat_endpoint_shows_the_button_without_searching_or_asking_the_model(client, llm, site):
    r = post_chat(client, site, "I want to talk to someone")
    body = r.json()
    assert r.status_code == 200 and body["escalate"] is True and body["reason"] == REASON
    assert body["citations"] == [] and "Talk to a person" in body["answer"]
    assert "adm@demo.test" in body["answer"]
    assert llm.calls == 0


def test_chat_endpoint_hindi_handoff_and_it_is_saved_as_an_escalation(client, llm, site):
    r = post_chat(client, site, "मुझे किसी से बात करनी है")
    body = r.json()
    assert detect_language(body["answer"]) == "hi" and body["escalate"] is True
    assert llm.calls == 0
    listed = client.get(
        "/api/v1/admin/demo/conversations?escalated=true", headers={"X-Admin-Key": "test-admin-key"}
    ).json()
    assert len(listed) == 1 and listed[0]["first_question"] == "मुझे किसी से बात करनी है"
    gaps = client.get("/api/v1/admin/demo/unanswered", headers={"X-Admin-Key": "test-admin-key"})
    assert [g["reason"] for g in gaps.json()] == [REASON]


def test_stream_endpoint_handoff(client, llm, site):
    with client.stream(
        "POST", url(site, "/chat/stream"), json={"message": "I want to talk to someone"}
    ) as r:
        events = sse_events(r)
    assert [e["event"] for e in events] == ["meta", "token", "done"]
    done = events[-1]["data"]
    assert done["answer"] == events[1]["data"]["text"] and done["escalate"] is True
    assert llm.calls == 0


def test_handoff_works_when_the_assistant_is_busy(client, llm, site, monkeypatch):
    from app.core.ratelimit import Busy, GenerationGate

    def busy(self):
        raise Busy()

    monkeypatch.setattr(GenerationGate, "slot", busy)
    r = post_chat(client, site, "I want to talk to someone")
    assert r.status_code == 200 and r.json()["escalate"] is True


def test_a_normal_question_still_goes_to_the_documents(client, llm, site):
    llm.reply = "Double sharing costs 1,05,000 [1]."
    body = post_chat(client, site).json()
    assert body["escalate"] is False and body["citations"][0]["source"] == "fees.md"


def test_hindi_question_with_nothing_found_gets_the_hindi_fallback_over_http(client, llm, site):
    body = post_chat(client, site, HINDI_ONLY_OFFTOPIC).json()
    assert body["escalate"] is True and detect_language(body["answer"]) == "hi"
    assert "adm@demo.test" in body["answer"] and llm.calls == 0


def test_shortcut_answer_is_none_for_a_normal_question():
    assert chat.shortcut_answer(tenant(), "What is the fee?", "en") is None


# ----------------------------------------------------------- the language line is the LAST line
@pytest.mark.parametrize(
    "question, lang",
    [
        ("What is the fee?", "en"),
        ("B.Tech CS கட்டணம் எவ்வளவு?", "en"),  # Tamil: still an English answer
        ("admissions time kab hai?", "en"),  # Hinglish: English answer
        (HINDI_FEE, "hi"),
    ],
)
def test_the_last_line_the_model_reads_names_the_answer_language(question, lang):
    hits = [make_hit("Fees", "The fee is 1,10,000.")]
    assert detect_language(question) == lang
    user = build_messages(tenant(), question, hits, None, lang)[-1]["content"]
    assert user.endswith(LANGUAGE_REMINDER[lang])
    assert f"QUESTION: {question}" in user
    assert "CONTEXT:" in user and user.index("CONTEXT:") < user.index("QUESTION:")


def test_the_english_line_says_english_only_and_the_hindi_line_says_hindi():
    assert "English only" in LANGUAGE_REMINDER["en"]
    assert "हिंदी" in LANGUAGE_REMINDER["hi"] and detect_language(LANGUAGE_REMINDER["hi"]) == "hi"


def test_history_turns_do_not_carry_the_reminder():
    hits = [make_hit("Fees", "The fee is 1,10,000.")]
    hist = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"}]
    msgs = build_messages(tenant(), "second", hits, hist, "en")
    assert [m["content"].count("English only") for m in msgs] == [0, 0, 0, 1]
