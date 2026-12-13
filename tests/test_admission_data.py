"""Phase 6, step 3 (portable part, runs on SQLite): the four fact tables, the demo data loader,
the migration, the settings and the .env writer. The Postgres-only permission tests are in
test_tools_readonly_pg.py."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select

from app.core.config import TOOLS_DB_ROLE, Settings
from app.db.models import AdmissionDate, HostelFee, ProgrammeSeats, TuitionFee
from app.tools.catalog import DEMO_CATALOG, EVENTS, PROGRAMMES, QUOTAS, ROOMS
from app.tools.demo_data import (
    DEMO_DIR,
    HOSTEL_FEES,
    IMPORTANT_DATES,
    load_demo_data,
    read_fee_csv,
)
from scripts.enable_tools_login import upsert_env_line

ROOT = Path(__file__).resolve().parents[1]
TABLES = {"tuition_fees", "programme_seats", "admission_dates", "hostel_fees"}


def _alembic(db_file: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": f"sqlite+pysqlite:///{db_file.as_posix()}"}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )


def _indian(n: int) -> str:
    """85000 -> '85,000', 105000 -> '1,05,000' (the grouping the documents use)."""
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join([*parts, tail])


# ------------------------------------------------------------------------------ migration


def test_migration_creates_the_four_tables_and_downgrade_removes_them(tmp_path):
    db = tmp_path / "m.db"
    up = _alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]
    engine = create_engine(f"sqlite+pysqlite:///{db.as_posix()}")
    insp = inspect(engine)
    assert TABLES <= set(insp.get_table_names())
    for table in TABLES:
        assert "tenant_id" in {c["name"] for c in insp.get_columns(table)}
        assert insp.get_unique_constraints(table), f"{table} has no unique key"
    engine.dispose()

    down = _alembic(db, "downgrade", "0003")
    assert down.returncode == 0, down.stderr[-2000:]
    engine = create_engine(f"sqlite+pysqlite:///{db.as_posix()}")
    names = set(inspect(engine).get_table_names())
    assert not (TABLES & names)
    assert "applications" in names  # Phase 7 is untouched
    engine.dispose()


def test_migration_and_models_agree_on_columns(tmp_path):
    db = tmp_path / "m.db"
    assert _alembic(db, "upgrade", "head").returncode == 0
    from app.db.base import Base

    engine = create_engine(f"sqlite+pysqlite:///{db.as_posix()}")
    insp = inspect(engine)
    for table in TABLES:
        model_cols = {c.name for c in Base.metadata.tables[table].columns}
        assert {c["name"] for c in insp.get_columns(table)} == model_cols
    engine.dispose()


# ------------------------------------------------------------------------------ the data


def test_csv_gives_every_programme_and_quota_from_the_catalog():
    fees, seats = read_fee_csv()
    assert len(fees) == 20
    assert set(seats) == set(PROGRAMMES)
    assert {q for _, q, _, _ in fees} <= {*QUOTAS, "all"}
    # B.Tech programmes have all three quotas, postgraduate ones one "all" row
    by_prog = {p: {q for pp, q, _, _ in fees if pp == p} for p in PROGRAMMES}
    assert by_prog["CSE"] == set(QUOTAS)
    assert by_prog["MBA"] == {"all"} == by_prog["M.Tech CSE (AI)"]


def test_known_values():
    fees, seats = read_fee_csv()
    table = {(p, q): (a, c) for p, q, a, c in fees}
    assert table[("CSE", "merit")] == (110000, "INR")
    assert table[("ECE", "management")] == (185000, "INR")
    assert table[("Civil", "nri")] == (6000, "USD")  # NOT rupees
    assert table[("MBA", "all")] == (120000, "INR")
    assert seats["CSE"] == 180 and seats["M.Tech CSE (AI)"] == 24


def test_constants_only_use_the_catalog_closed_lists():
    assert {r for r, _, _ in HOSTEL_FEES} == set(ROOMS)
    assert {e for e, _, _, _ in IMPORTANT_DATES} == set(EVENTS)
    for _, _, start, end in IMPORTANT_DATES:
        assert end is None or end >= start


def test_every_catalog_tool_has_a_table_behind_it():
    assert {t.name for t in DEMO_CATALOG} == {
        "get_tuition_fee", "get_seat_count", "get_important_date", "get_hostel_fee"
    }


# ---- the database must say what the documents say


def _md(name: str) -> str:
    return (DEMO_DIR / name).read_text(encoding="utf-8")


def _section_rows(text: str, heading_part: str) -> dict[str, int]:
    section = next(s for s in text.split("\n## ") if heading_part in s.splitlines()[0])
    rows = {}
    for m in re.finditer(r"^\|\s*([^|]+?)\s*\|\s*([\d,]+)\s*\|\s*$", section, flags=re.M):
        rows[m.group(1)] = int(m.group(2).replace(",", ""))
    return rows


def test_fees_match_the_fee_structure_document():
    text = _md("02_fee_structure.md")
    merit = _section_rows(text, "Merit quota")
    management = _section_rows(text, "Management quota")
    fees, _ = read_fee_csv()
    db = {(p, q): a for p, q, a, _ in fees}
    assert len(merit) == len(management) == 6
    for programme, amount in merit.items():
        assert db[(programme, "merit")] == amount, programme
    for programme, amount in management.items():
        assert db[(programme, "management")] == amount, programme
    assert "USD 6,000" in text
    assert all(db[(p, "nri")] == 6000 for p in merit)
    assert db[("M.Tech CSE (AI)", "all")] == int(
        re.search(r"M\.Tech CSE \(AI\): ([\d,]+)", text).group(1).replace(",", "")
    )
    assert db[("MBA", "all")] == int(re.search(r"MBA: ([\d,]+)", text).group(1).replace(",", ""))


def test_hostel_fees_match_the_hostel_document():
    text = _md("05_hostel_and_facilities.md")
    names = {"triple_sharing": "Triple sharing", "double_sharing": "Double sharing",
             "single_ac": "Single room with AC"}
    for room, amount, _ in HOSTEL_FEES:
        pattern = rf"^\|\s*{re.escape(names[room])}\s*\|\s*{re.escape(_indian(amount))}\s*\|"
        assert re.search(pattern, text, flags=re.M), room


def test_dates_match_the_calendar_document():
    text = _md("07_important_dates.md")
    for _, label, start, end in IMPORTANT_DATES:
        month = start.strftime("%B")
        if end is None:
            when = f"{start.day} {month} {start.year}"
        else:
            assert end.month == start.month  # the documents write ranges inside one month
            when = f"{start.day} to {end.day} {month} {start.year}"
        pattern = rf"^\|\s*{re.escape(label)}[^|]*\|\s*{re.escape(when)}\s*\|"
        assert re.search(pattern, text, flags=re.M), (label, when)


# ------------------------------------------------------------------------------ the loader


def test_loader_inserts_everything_once_and_is_repeatable(db_session, make_tenant):
    tenant = make_tenant("demo-college")
    first = load_demo_data(db_session, tenant.id)
    db_session.commit()
    assert first == {"tuition_fees": 20, "programme_seats": 8, "admission_dates": 10,
                     "hostel_fees": 3}
    second = load_demo_data(db_session, tenant.id)
    db_session.commit()
    assert second == {k: 0 for k in first}
    assert db_session.scalar(select(func.count()).select_from(TuitionFee)) == 20


def test_loader_refreshes_a_changed_value_instead_of_duplicating(db_session, make_tenant):
    tenant = make_tenant("demo-college")
    load_demo_data(db_session, tenant.id)
    db_session.commit()
    row = db_session.scalar(select(HostelFee).where(HostelFee.room_type == "single_ac"))
    row.amount = 1
    db_session.commit()
    load_demo_data(db_session, tenant.id)
    db_session.commit()
    rows = db_session.scalars(select(HostelFee).where(HostelFee.room_type == "single_ac")).all()
    assert [r.amount for r in rows] == [160000]


def test_two_tenants_get_separate_rows(db_session, make_tenant):
    a, b = make_tenant("a"), make_tenant("b")
    load_demo_data(db_session, a.id)
    load_demo_data(db_session, b.id)
    db_session.commit()
    for model in (TuitionFee, ProgrammeSeats, AdmissionDate, HostelFee):
        per_tenant = dict(
            db_session.execute(select(model.tenant_id, func.count()).group_by(model.tenant_id)).all()
        )
        assert set(per_tenant) == {a.id, b.id}
        assert per_tenant[a.id] == per_tenant[b.id]


def test_loader_rejects_a_value_outside_the_catalog(tmp_path, db_session, make_tenant):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "Programme,Quota,Annual Tuition Fee,Currency,Total Programme Seats\n"
        "B.Tech Astrology,Merit,1,INR,10\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown programme"):
        load_demo_data(db_session, make_tenant("x").id, csv_path=bad)
    bad.write_text(
        "Programme,Quota,Annual Tuition Fee,Currency,Total Programme Seats\n"
        "B.Tech CSE,VIP,1,INR,10\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown quota"):
        load_demo_data(db_session, make_tenant("y").id, csv_path=bad)


def test_loader_rejects_two_seat_totals_for_one_programme(tmp_path, db_session, make_tenant):
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "Programme,Quota,Annual Tuition Fee,Currency,Total Programme Seats\n"
        "B.Tech CSE,Merit,1,INR,10\nB.Tech CSE,Management,2,INR,11\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="two seat totals"):
        read_fee_csv(bad)


def test_csv_with_a_utf8_bom_still_loads(tmp_path):
    f = tmp_path / "bom.csv"
    f.write_bytes(
        b"\xef\xbb\xbfProgramme,Quota,Annual Tuition Fee,Currency,Total Programme Seats\r\n"
        b"MBA,All,120000,INR,60\r\n"
    )
    fees, seats = read_fee_csv(f)
    assert fees == [("MBA", "all", 120000, "INR")] and seats == {"MBA": 60}


# ------------------------------------------------------------------------------ settings


def test_tools_are_off_by_default():
    assert Settings(database_url="postgresql+psycopg://a:b@h:5433/d").tools_url() is None


def test_tools_url_swaps_user_and_password_and_keeps_host():
    s = Settings(database_url="postgresql+psycopg://admission:admission@db:5432/admission",
                 tools_db_password="pw-1234567890abcdef")
    assert s.tools_url() == (
        f"postgresql+psycopg://{TOOLS_DB_ROLE}:pw-1234567890abcdef@db:5432/admission"
    )


def test_tools_url_is_never_derived_for_sqlite():
    s = Settings(database_url="sqlite+pysqlite://", tools_db_password="x" * 20)
    assert s.tools_url() is None


def test_explicit_tools_url_wins():
    s = Settings(database_url="postgresql+psycopg://a:b@h/d", tools_db_password="x" * 20,
                 tools_database_url="postgresql+psycopg://r:p@other/d")
    assert s.tools_url() == "postgresql+psycopg://r:p@other/d"


def test_role_name_in_the_migration_matches_the_setting():
    text = (ROOT / "migrations" / "versions" / "0004_admission_data_tables.py").read_text(
        encoding="utf-8"
    )
    assert text.count(TOOLS_DB_ROLE) >= 10
    assert set(re.findall(r"admission_tools_\w+", text)) == {TOOLS_DB_ROLE}


# ------------------------------------------------------------------------------ .env writer


@pytest.mark.parametrize(
    "before, after",
    [
        (b"A=1\nB=2\n", b"A=1\nB=2\nTOOLS_DB_PASSWORD=pw\n"),
        (b"A=1\nB=2", b"A=1\nB=2\nTOOLS_DB_PASSWORD=pw\n"),  # no final newline: not glued to B=2
        (b"A=1\r\nB=2\r\n", b"A=1\r\nB=2\r\nTOOLS_DB_PASSWORD=pw\r\n"),  # Windows endings kept
        (b"\xef\xbb\xbfA=1\r\n", b"\xef\xbb\xbfA=1\r\nTOOLS_DB_PASSWORD=pw\r\n"),  # BOM kept
        (b"A=1\nTOOLS_DB_PASSWORD=old\nB=2\n", b"A=1\nB=2\nTOOLS_DB_PASSWORD=pw\n"),  # replaced
        (b"", b"TOOLS_DB_PASSWORD=pw\n"),
    ],
)
def test_env_writer_keeps_the_file_intact(tmp_path, before, after):
    f = tmp_path / ".env"
    f.write_bytes(before)
    upsert_env_line(f, "TOOLS_DB_PASSWORD", "pw")
    assert f.read_bytes() == after


def test_env_writer_creates_a_missing_file_and_can_remove_the_line(tmp_path):
    f = tmp_path / ".env"
    upsert_env_line(f, "TOOLS_DB_PASSWORD", "pw")
    assert f.read_bytes() == b"TOOLS_DB_PASSWORD=pw\n"
    upsert_env_line(f, "TOOLS_DB_PASSWORD", None)
    assert f.read_bytes() == b""


def test_env_writer_does_not_touch_similarly_named_keys(tmp_path):
    f = tmp_path / ".env"
    f.write_bytes(b"TOOLS_DB_PASSWORD_OLD=keep\nTOOLS_DB_PASSWORD=old\n")
    upsert_env_line(f, "TOOLS_DB_PASSWORD", "new")
    assert f.read_bytes() == b"TOOLS_DB_PASSWORD_OLD=keep\nTOOLS_DB_PASSWORD=new\n"
