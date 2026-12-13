"""Hindi answer templates for the database tools (Phase 10, step 1).

Same rule as the English ones in format.py: the sentence is a fixed template and every number or
date is copied from the stored row. The model never writes them. Programme names, hostel
"includes" text and date labels are stored in English by the institution and stay as stored.
Digits stay 0-9 and rupee amounts keep Indian grouping, exactly like the English text.
"""

from datetime import date

from app.tools.executor import ToolResult
from app.tools.format import money

QUOTA_LABEL = {
    "merit": "मेरिट कोटा",
    "management": "मैनेजमेंट कोटा",
    "nri": "एनआरआई / विदेशी नागरिक कोटा",
}
ROOM_LABEL = {
    "triple_sharing": "ट्रिपल शेयरिंग",
    "double_sharing": "डबल शेयरिंग",
    "single_ac": "एसी वाला सिंगल रूम",
}
HEADING = {
    "get_tuition_fee": "ट्यूशन फीस",
    "get_seat_count": "सीटें",
    "get_important_date": "प्रवेश कैलेंडर",
    "get_hostel_fee": "हॉस्टल फीस",
}
MONTHS = (
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
)  # fmt: skip


def date_text(start: date, end: date | None = None) -> str:
    """'16 मई 2027', '8 से 12 जून 2027', '30 जून से 2 जुलाई 2027'."""
    first = f"{start.day} {MONTHS[start.month - 1]}"
    if end is None or end == start:
        return f"{first} {start.year}"
    last = f"{end.day} {MONTHS[end.month - 1]} {end.year}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day} से {last}"
    return f"{first} से {last}"


def _fee(result: ToolResult) -> str:
    rows = result.rows
    programme = rows[0]["programme"]
    if len(rows) == 1:
        r = rows[0]
        if r["quota"] == "all":
            return (
                f"{programme} की ट्यूशन फीस प्रति वर्ष {money(r['amount'], r['currency'])} है, "
                "सभी कोटा के लिए समान।"
            )
        quota = QUOTA_LABEL.get(r["quota"], r["quota"])
        return (
            f"{programme} ({quota}) की ट्यूशन फीस प्रति वर्ष "
            f"{money(r['amount'], r['currency'])} है।"
        )
    lines = [f"{programme} की प्रति वर्ष ट्यूशन फीस:"]
    for r in rows:
        quota = QUOTA_LABEL.get(r["quota"], r["quota"])
        lines.append(f"- {quota}: {money(r['amount'], r['currency'])}")
    return "\n".join(lines)


def _seats(result: ToolResult) -> str:
    rows = result.rows
    if len(rows) == 1:
        return f"{rows[0]['programme']} में कुल {rows[0]['seats']} सीटें हैं।"
    return "प्रोग्राम के अनुसार सीटें:\n" + "\n".join(
        f"- {r['programme']}: {r['seats']}" for r in rows
    )


def _date(result: ToolResult) -> str:
    r = result.rows[0]
    return f"{r['label']}: {date_text(r['starts_on'], r['ends_on'])}।"


def _hostel(result: ToolResult) -> str:
    rows = result.rows

    def includes(r: dict) -> str:
        return f", जिसमें {r['includes']} शामिल है" if r.get("includes") else ""

    if len(rows) == 1:
        r = rows[0]
        room = ROOM_LABEL.get(r["room_type"], r["room_type"].replace("_", " "))
        fee = f"प्रति वर्ष {money(r['amount'], r['currency'])} है"
        return f"{room} के लिए हॉस्टल फीस {fee}{includes(r)}।"
    return "प्रति वर्ष हॉस्टल फीस:\n" + "\n".join(
        f"- {ROOM_LABEL.get(r['room_type'], r['room_type'])}: "
        f"प्रति वर्ष {money(r['amount'], r['currency'])}{includes(r)}"
        for r in rows
    )


BUILDERS = {
    "get_tuition_fee": _fee,
    "get_seat_count": _seats,
    "get_important_date": _date,
    "get_hostel_fee": _hostel,
}
