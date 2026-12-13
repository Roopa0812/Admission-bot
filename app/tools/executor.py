"""The approved queries (Phase 6, step 4): one fixed, read-only query per tool.

There is no SQL string anywhere in this file and nothing from the model or the applicant is ever
pasted into a query: every query is built from the table definitions and receives its values as bind
parameters. The values are checked against the tool catalog's closed lists first, so even a bug in
the router could not put free text into a query.

Rules about missing arguments (an applicant's question rarely names everything):
  fee    programme missing -> no answer here (the documents explain fees better than 20 rows);
         quota missing     -> every quota of that programme;
  seats  programme missing -> all programmes (a short list);
  date   event missing     -> no answer here;
  hostel room missing      -> all room types (a short list).
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, select

from app.db.models import AdmissionDate, HostelFee, ProgrammeSeats, TuitionFee
from app.tools.catalog import DEMO_CATALOG, EVENTS, PROGRAMMES, QUOTAS, ROOMS, ParsedCall, ToolSpec

QUOTA_ORDER = (*QUOTAS, "all")  # "all" = one fee for every quota (postgraduate programmes)


@dataclass
class ToolResult:
    tool: str
    args: dict[str, str]
    rows: list[dict[str, Any]] = field(default_factory=list)


def _as_date(value: Any) -> date:
    """Postgres returns a date, SQLite (used in tests) returns text."""
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _clean_args(call: ParsedCall, catalog: tuple[ToolSpec, ...]) -> dict[str, str] | None:
    """The call's arguments if the tool exists and every value is on its closed list, else None."""
    spec = next((t for t in catalog if t.name == call.tool), None)
    if spec is None:
        return None
    for name, value in call.args.items():
        param = spec.param(name)
        if param is None or value not in param.values:
            return None
    return dict(call.args)


def run_tool(
    conn: Connection,
    tenant_id: UUID,
    call: ParsedCall,
    catalog: tuple[ToolSpec, ...] = DEMO_CATALOG,
) -> ToolResult | None:
    """Run the approved query for a routed call. None = this tool cannot answer (use the
    documents); a result with no rows = nothing stored for it (also use the documents)."""
    args = _clean_args(call, catalog)
    if args is None:
        return None

    if call.tool == "get_tuition_fee":
        if "programme" not in args:
            return None
        q = select(TuitionFee.programme, TuitionFee.quota, TuitionFee.amount, TuitionFee.currency)
        q = q.where(TuitionFee.tenant_id == tenant_id, TuitionFee.programme == args["programme"])
        if "quota" in args:  # a programme with one fee for everybody is stored as quota "all"
            q = q.where(TuitionFee.quota.in_([args["quota"], "all"]))
        rows = [dict(r._mapping) for r in conn.execute(q)]
        rows.sort(key=lambda r: QUOTA_ORDER.index(r["quota"]) if r["quota"] in QUOTA_ORDER else 99)
        return ToolResult(call.tool, args, rows)

    if call.tool == "get_seat_count":
        q = select(ProgrammeSeats.programme, ProgrammeSeats.seats).where(
            ProgrammeSeats.tenant_id == tenant_id
        )
        if "programme" in args:
            q = q.where(ProgrammeSeats.programme == args["programme"])
        rows = [dict(r._mapping) for r in conn.execute(q)]
        order = {name: i for i, name in enumerate(PROGRAMMES)}
        rows.sort(key=lambda r: order.get(r["programme"], 99))
        return ToolResult(call.tool, args, rows)

    if call.tool == "get_important_date":
        if "event" not in args or args["event"] not in EVENTS:
            return None
        q = select(
            AdmissionDate.event, AdmissionDate.label, AdmissionDate.starts_on, AdmissionDate.ends_on
        ).where(AdmissionDate.tenant_id == tenant_id, AdmissionDate.event == args["event"])
        rows = []
        for r in conn.execute(q):
            row = dict(r._mapping)
            row["starts_on"] = _as_date(row["starts_on"])
            row["ends_on"] = _as_date(row["ends_on"]) if row["ends_on"] else None
            rows.append(row)
        return ToolResult(call.tool, args, rows)

    if call.tool == "get_hostel_fee":
        q = select(
            HostelFee.room_type, HostelFee.amount, HostelFee.currency, HostelFee.includes
        ).where(HostelFee.tenant_id == tenant_id)
        if "room_type" in args:
            q = q.where(HostelFee.room_type == args["room_type"])
        rows = [dict(r._mapping) for r in conn.execute(q)]
        rows.sort(key=lambda r: ROOMS.index(r["room_type"]) if r["room_type"] in ROOMS else 99)
        return ToolResult(call.tool, args, rows)

    return None
