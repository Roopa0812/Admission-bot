"""Turn database rows into the answer text (Phase 6, step 4). English here, Hindi in format_hi.

The text is built here from fixed templates, so every number and date in a database answer is
exactly what is stored: no model writes or rephrases it. Amounts use Indian digit grouping for
rupees (1,10,000) and ordinary grouping for other currencies (USD 6,000).
"""

from dataclasses import dataclass
from datetime import date

from app.tools.executor import ToolResult

QUOTA_LABEL = {
    "merit": "merit quota",
    "management": "management quota",
    "nri": "NRI / foreign national quota",
}
ROOM_LABEL = {
    "triple_sharing": "Triple sharing",
    "double_sharing": "Double sharing",
    "single_ac": "Single room with AC",
}
ROOM_PHRASE = {
    "triple_sharing": "a triple-sharing room",
    "double_sharing": "a double-sharing room",
    "single_ac": "a single room with AC",
}
HEADING = {
    "get_tuition_fee": "Tuition fees",
    "get_seat_count": "Seats",
    "get_important_date": "Admission calendar",
    "get_hostel_fee": "Hostel fees",
}


@dataclass
class Formatted:
    text: str  # what the applicant reads (ends with the citation mark [1])
    heading: str  # section shown in the citation
    snippet: str  # the same facts without the citation mark


def indian_grouping(n: int) -> str:
    """110000 -> '1,10,000'; 85000 -> '85,000'."""
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join([*groups, tail])
    return ("-" if n < 0 else "") + s


def money(amount: int, currency: str) -> str:
    if currency.upper() == "INR":
        return f"₹{indian_grouping(amount)}"
    return f"{currency.upper()} {amount:,}"


def date_text(start: date, end: date | None = None) -> str:
    """'16 May 2027', '8 to 12 June 2027', '30 June to 2 July 2027'."""
    if end is None or end == start:
        return f"{start.day} {start:%B} {start.year}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day} to {end.day} {end:%B} {end.year}"
    return f"{start.day} {start:%B} to {end.day} {end:%B} {end.year}"


def _fee(result: ToolResult) -> str:
    rows = result.rows
    programme = rows[0]["programme"]
    if len(rows) == 1:
        r = rows[0]
        if r["quota"] == "all":
            return (
                f"The tuition fee for {programme} is {money(r['amount'], r['currency'])} per year, "
                "the same for every quota."
            )
        quota = QUOTA_LABEL.get(r["quota"], r["quota"])
        return (
            f"The tuition fee for {programme} ({quota}) is "
            f"{money(r['amount'], r['currency'])} per year."
        )
    lines = [f"Tuition fee per year for {programme}:"]
    for r in rows:
        quota = QUOTA_LABEL.get(r["quota"], r["quota"])
        lines.append(f"- {quota[0].upper() + quota[1:]}: {money(r['amount'], r['currency'])}")
    return "\n".join(lines)


def _seats(result: ToolResult) -> str:
    rows = result.rows
    if len(rows) == 1:
        return f"{rows[0]['programme']} has {rows[0]['seats']} seats in total."
    return "Seats per programme:\n" + "\n".join(f"- {r['programme']}: {r['seats']}" for r in rows)


def _date(result: ToolResult) -> str:
    r = result.rows[0]
    return f"{r['label']}: {date_text(r['starts_on'], r['ends_on'])}."


def _hostel(result: ToolResult) -> str:
    rows = result.rows

    def one(r: dict) -> str:
        includes = f", including {r['includes']}" if r.get("includes") else ""
        return f"{money(r['amount'], r['currency'])} per year{includes}"

    if len(rows) == 1:
        r = rows[0]
        room = ROOM_PHRASE.get(r["room_type"], r["room_type"].replace("_", " "))
        return f"The hostel fee for {room} is {one(r)}."
    return "Hostel fee per year:\n" + "\n".join(
        f"- {ROOM_LABEL.get(r['room_type'], r['room_type'])}: {one(r)}" for r in rows
    )


_BUILDERS = {
    "get_tuition_fee": _fee,
    "get_seat_count": _seats,
    "get_important_date": _date,
    "get_hostel_fee": _hostel,
}


def format_result(result: ToolResult, lang: str = "en") -> Formatted | None:
    """The answer for a result, or None when there is nothing (the documents answer instead).

    lang "hi" uses the fixed Hindi templates (app/tools/format_hi.py); any other value is English.
    Either way the text comes from templates, never from the model.
    """
    from app.tools import format_hi  # local import: format_hi uses the helpers above

    hindi = lang == "hi"
    builder = (format_hi.BUILDERS if hindi else _BUILDERS).get(result.tool)
    if builder is None or not result.rows:
        return None
    body = builder(result)
    return Formatted(
        text=f"{body} [1]",
        heading=(format_hi.HEADING if hindi else HEADING)[result.tool],
        snippet=" ".join(body.split())[:240],
    )
