"""Run the real Alembic migrations on a throw-away SQLite file (Postgres-only parts are skipped
by the migrations themselves) and check that Phase 7 tables arrive and leave cleanly."""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect

ROOT = Path(__file__).resolve().parents[1]


def alembic(db_file: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": f"sqlite+pysqlite:///{db_file.as_posix()}"}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )


def test_upgrade_to_head_creates_the_application_tables_and_downgrade_removes_them(tmp_path):
    db = tmp_path / "m.db"
    up = alembic(db, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-2000:]
    engine = create_engine(f"sqlite+pysqlite:///{db.as_posix()}")
    insp = inspect(engine)
    assert {"application_forms", "applications"} <= set(insp.get_table_names())
    cols = {c["name"] for c in insp.get_columns("applications")}
    assert {"ref", "status", "answers", "checklist", "form_snapshot", "consent_at",
            "expires_at", "submitted_at", "staff_note"} <= cols
    index_names = {i["name"] for i in insp.get_indexes("applications")}
    assert {"ix_applications_tenant_ref", "ix_applications_expires_at"} <= index_names
    engine.dispose()

    down = alembic(db, "downgrade", "0002")
    assert down.returncode == 0, down.stderr[-2000:]
    engine = create_engine(f"sqlite+pysqlite:///{db.as_posix()}")
    assert "applications" not in inspect(engine).get_table_names()
    engine.dispose()
