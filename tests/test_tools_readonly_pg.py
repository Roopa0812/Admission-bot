"""Phase 6, step 3: what ONLY Postgres can enforce.

The read-only role (admission_tools_ro) must be able to read the four fact tables, see one
tenant's rows at a time, and do nothing else: no writes, no other tables, no DDL, no escalation.
SQLite has no roles, so these tests need a real Postgres and are skipped unless PG_TEST_URL is set:

    PG_TEST_URL=postgresql+psycopg://admission:admission@localhost:5433/admission_test pytest

The test database is wiped and rebuilt with the real Alembic migrations. The connecting user must
be allowed to create roles (the Docker user `admission` is a superuser, so it is).
"""

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.core.config import TOOLS_DB_ROLE, Settings
from app.core.security import new_site_key
from app.db.base import Base
from app.db.models import HostelFee, Tenant, TuitionFee
from app.services import tool_answers
from app.tools.catalog import ParsedCall
from app.tools.demo_data import load_demo_data
from app.tools.executor import run_tool
from app.tools.readonly_db import tenant_connection, tools_engine
from tests.conftest import FakeLLM

PG_URL = os.environ.get("PG_TEST_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="PG_TEST_URL not set")

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "test_pw_0123456789abcdef"
FACT_TABLES = ("tuition_fees", "programme_seats", "admission_dates", "hostel_fees")
EXPECTED_ROWS = {"tuition_fees": 20, "programme_seats": 8, "admission_dates": 10, "hostel_fees": 3}


def _alembic(*args: str, url: str | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": url or PG_URL}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=180,
    )


def _reset(engine) -> None:
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))



def _save_role_login(engine) -> tuple[bool, str | None]:
    """(can log in, stored password hash). The hash needs a superuser; without one it is None."""
    with engine.connect() as c:
        can_login = bool(
            c.execute(
                text("SELECT rolcanlogin FROM pg_roles WHERE rolname = :r"), {"r": TOOLS_DB_ROLE}
            ).scalar()
        )
        try:
            hashed = c.execute(
                text("SELECT rolpassword FROM pg_authid WHERE rolname = :r"), {"r": TOOLS_DB_ROLE}
            ).scalar()
        except DBAPIError:
            hashed = None
    return can_login, hashed


def _restore_role_login(engine, saved: tuple[bool, str | None]) -> None:
    can_login, hashed = saved
    with engine.begin() as c:
        if can_login and hashed and "'" not in hashed:
            # exec_driver_sql: text() would read the ":" inside the hash as a bind parameter
            c.exec_driver_sql(f"ALTER ROLE {TOOLS_DB_ROLE} LOGIN PASSWORD '{hashed}'")
        else:
            c.execute(text(f"ALTER ROLE {TOOLS_DB_ROLE} NOLOGIN PASSWORD NULL"))

@pytest.fixture(scope="module")
def admin():
    engine = create_engine(PG_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def world(admin):
    """Fresh database built by the real migrations, with two tenants that have different data."""
    _reset(admin)
    done = _alembic("upgrade", "head")
    assert done.returncode == 0, done.stderr[-3000:]
    factory = sessionmaker(bind=admin, autoflush=False, expire_on_commit=False)
    ids = {}
    with factory() as db:
        for slug in ("college-a", "college-b"):
            t = Tenant(slug=slug, name=slug, site_key=new_site_key(), settings={})
            db.add(t)
            db.flush()
            load_demo_data(db, t.id)
            ids[slug] = t.id
        db.flush()
        # make tenant B recognisably different
        b = ids["college-b"]
        db.query(TuitionFee).filter_by(tenant_id=b, programme="CSE", quota="merit").one().amount = 1
        db.query(HostelFee).filter_by(tenant_id=b, room_type="single_ac").one().amount = 2
        db.commit()
    # A role belongs to the whole Postgres server, not to one database: if you already switched
    # the tools on for your real database, these tests must not take that login away.
    saved = _save_role_login(admin)
    with admin.begin() as c:
        c.execute(text(f"ALTER ROLE {TOOLS_DB_ROLE} LOGIN PASSWORD '{PASSWORD}'"))
    yield {"a": ids["college-a"], "b": ids["college-b"]}
    _restore_role_login(admin, saved)
    _reset(admin)
    Base.metadata.drop_all(admin)


@pytest.fixture(scope="module")
def ro_url():
    return make_url(PG_URL).set(username=TOOLS_DB_ROLE, password=PASSWORD)


@pytest.fixture(scope="module")
def ro(world, ro_url):
    engine = create_engine(ro_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


def _run(ro, sql: str, *, tenant=None, read_write=False):
    """Run one statement as the read-only role in its own transaction; return the rows."""
    with ro.connect() as conn:
        if read_write:  # override the role's read-only default so ONLY the grants are tested
            conn.execute(text("SET TRANSACTION READ WRITE"))
        if tenant is not None:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)})
        result = conn.execute(text(sql))
        return result.all() if result.returns_rows else []


def _refused(ro, sql: str, message: str, **kw) -> None:
    with pytest.raises(DBAPIError) as e:
        _run(ro, sql, **kw)
    assert message in str(e.value.orig).lower(), str(e.value.orig)


# ------------------------------------------------------------------ what the role may read


@pytest.mark.parametrize("table", FACT_TABLES)
def test_reads_only_its_own_tenants_rows(ro, world, table):
    (n,) = _run(ro, f"SELECT count(*) FROM {table}", tenant=world["a"])[0]
    assert n == EXPECTED_ROWS[table]  # not doubled by tenant B's rows


@pytest.mark.parametrize("table", FACT_TABLES)
def test_no_tenant_set_means_no_rows(ro, table):
    assert _run(ro, f"SELECT count(*) FROM {table}")[0][0] == 0


@pytest.mark.parametrize("table", FACT_TABLES)
def test_empty_tenant_setting_means_no_rows_not_an_error(ro, table):
    with ro.connect() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', '', true)"))
        assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0


def test_a_tenant_cannot_see_the_other_tenants_rows(ro, world):
    rows = _run(
        ro, "SELECT count(*) FROM tuition_fees WHERE tenant_id = :b".replace(":b", f"'{world['b']}'"),
        tenant=world["a"],
    )
    assert rows[0][0] == 0


def test_each_tenant_sees_its_own_values(ro, world):
    q = "SELECT amount FROM tuition_fees WHERE programme='CSE' AND quota='merit'"
    assert _run(ro, q, tenant=world["a"]) == [(110000,)]
    assert _run(ro, q, tenant=world["b"]) == [(1,)]


def test_a_malformed_tenant_setting_is_an_error_never_a_leak(ro):
    with ro.connect() as conn:
        conn.execute(text("SELECT set_config('app.tenant_id', 'not-a-uuid', true)"))
        with pytest.raises(DBAPIError):
            conn.execute(text("SELECT count(*) FROM tuition_fees")).all()


def test_unknown_tenant_id_sees_nothing(ro):
    assert _run(ro, "SELECT count(*) FROM hostel_fees", tenant=uuid.uuid4())[0][0] == 0


# ------------------------------------------------------------------ what the role may NOT do


@pytest.mark.parametrize("table", FACT_TABLES)
@pytest.mark.parametrize(
    "verb",
    [
        "INSERT INTO {t} SELECT * FROM {t} WHERE false",
        "UPDATE {t} SET tenant_id = tenant_id",
        "DELETE FROM {t}",
        "TRUNCATE {t}",
    ],
)
def test_writes_are_refused_by_the_grants_even_in_a_read_write_transaction(ro, table, verb):
    _refused(ro, verb.format(t=table), "permission denied", read_write=True)


@pytest.mark.parametrize("table", FACT_TABLES)
def test_writes_are_also_refused_by_the_read_only_default(ro, table):
    _refused(ro, f"DELETE FROM {table}", "read-only transaction")


def _other_tables() -> list[str]:
    return sorted({*Base.metadata.tables} - set(FACT_TABLES)) + ["alembic_version"]


def test_the_list_of_other_tables_is_not_empty():
    names = _other_tables()
    assert {"tenants", "users", "applications", "chunks", "chat_messages"} <= set(names)


@pytest.mark.parametrize("table", _other_tables())
def test_every_other_table_is_unreadable(ro, table):
    _refused(ro, f"SELECT * FROM {table}", "permission denied", tenant=None)


def test_applicant_personal_data_is_unreachable_even_with_a_tenant_set(ro, world):
    _refused(ro, "SELECT answers FROM applications", "permission denied", tenant=world["a"])
    _refused(ro, "SELECT password_hash FROM users", "permission denied", tenant=world["a"])


@pytest.mark.parametrize(
    "ddl",
    [
        "CREATE TABLE sneaky (x int)",
        "DROP TABLE tuition_fees",
        "ALTER TABLE tuition_fees ADD COLUMN x int",
        "CREATE INDEX sneaky_ix ON tuition_fees (amount)",
        "CREATE VIEW sneaky_v AS SELECT 1",
        "CREATE SCHEMA sneaky_s",
        "CREATE EXTENSION IF NOT EXISTS hstore",
    ],
)
def test_no_schema_changes(ro, ddl):
    with pytest.raises(DBAPIError):
        _run(ro, ddl, read_write=True)


@pytest.mark.parametrize(
    "sql",
    [
        "SET ROLE admission",
        "SET SESSION AUTHORIZATION admission",
        "SELECT pg_read_file('/etc/passwd')",
        "COPY tuition_fees TO PROGRAM 'id'",
        "COPY tuition_fees TO '/tmp/leak.csv'",
        "CREATE ROLE sneaky LOGIN",
        "ALTER ROLE admission_tools_ro SUPERUSER",
        "GRANT SELECT ON users TO admission_tools_ro",
    ],
)
def test_no_escalation(ro, sql):
    with pytest.raises(DBAPIError):
        _run(ro, sql, read_write=True)


def test_role_attributes(admin):
    with admin.connect() as c:
        row = c.execute(
            text(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, "
                "rolcanlogin, rolconnlimit FROM pg_roles WHERE rolname = :r"
            ),
            {"r": TOOLS_DB_ROLE},
        ).one()
    assert row == (False, False, False, False, False, True, 5)


def test_role_defaults_are_read_only_with_short_timeouts(ro):
    assert _run(ro, "SHOW default_transaction_read_only") == [("on",)]
    assert _run(ro, "SHOW statement_timeout") == [("5s",)]
    assert _run(ro, "SHOW idle_in_transaction_session_timeout") == [("10s",)]


def test_a_runaway_query_is_cancelled_by_the_timeout(ro):
    start = time.monotonic()
    with pytest.raises(DBAPIError):
        _run(ro, "SELECT pg_sleep(30)")
    assert time.monotonic() - start < 15


def test_the_role_is_a_member_of_no_other_role(admin):
    with admin.connect() as c:
        n = c.execute(
            text(
                "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member "
                "WHERE r.rolname = :r"
            ),
            {"r": TOOLS_DB_ROLE},
        ).scalar()
    assert n == 0


def test_no_policy_applies_to_anyone_but_the_tools_role(admin):
    with admin.connect() as c:
        rows = c.execute(text("SELECT tablename, roles, cmd FROM pg_policies")).all()
    assert {r[0] for r in rows} == set(FACT_TABLES)
    assert all(list(r[1]) == [TOOLS_DB_ROLE] and r[2] == "SELECT" for r in rows)


def test_the_applications_own_connection_is_not_affected_by_row_security(admin, world):
    with admin.connect() as c:  # the app's normal user owns the tables
        n = c.execute(text("SELECT count(*) FROM tuition_fees")).scalar()
    assert n == 40  # both tenants, no tenant setting needed


# ------------------------------------------------------------------ the helper the tools use


def test_tenant_connection_shows_only_that_tenant_and_is_read_only(ro, world):
    with tenant_connection(ro, world["b"]) as conn:
        assert conn.execute(text("SELECT count(*) FROM tuition_fees")).scalar() == 20
        assert conn.execute(
            text("SELECT amount FROM tuition_fees WHERE programme='CSE' AND quota='merit'")
        ).scalar() == 1
        assert conn.execute(text("SHOW transaction_read_only")).scalar() == "on"


def test_tenant_connection_does_not_leak_between_requests(ro, world):
    with tenant_connection(ro, world["a"]) as conn:
        assert conn.execute(text("SELECT count(*) FROM hostel_fees")).scalar() == 3
    # the same pooled connection, used the plain way afterwards, must see nothing
    with ro.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM hostel_fees")).scalar() == 0
    with tenant_connection(ro, world["b"]) as conn:
        assert conn.execute(
            text("SELECT amount FROM hostel_fees WHERE room_type='single_ac'")
        ).scalar() == 2


def test_tools_engine_follows_the_settings(world):
    base = make_url(PG_URL).render_as_string(hide_password=False)
    assert tools_engine(Settings(database_url=base)) is None
    engine = tools_engine(Settings(database_url=base, tools_db_password=PASSWORD))
    assert engine is not None
    with tenant_connection(engine, world["a"]) as conn:
        assert conn.execute(text("SELECT count(*) FROM programme_seats")).scalar() == 8


def test_a_wrong_password_cannot_log_in(world, ro_url):
    bad = create_engine(ro_url.set(password="wrong_password_0123456789"))
    with pytest.raises(DBAPIError):
        bad.connect()
    bad.dispose()


# ------------------------------------------------------------------ step 4: the whole path


def _live(password: str | None = PASSWORD) -> Settings:
    base = make_url(PG_URL).render_as_string(hide_password=False)
    return Settings(database_url=base, tools_db_password=password or "")


def _tenant(tenant_id) -> SimpleNamespace:
    return SimpleNamespace(id=tenant_id, name="Demo", settings={tool_answers.TENANT_SWITCH: True})


def _ask(tenant_id, question: str):
    llm = FakeLLM()
    answer = tool_answers.try_tool_answer(_live(), llm, _tenant(tenant_id), question)
    assert llm.calls == 0
    return answer


def test_each_tenant_is_answered_from_its_own_rows_through_the_real_role(world):
    q = "What is the tuition fee for CSE under merit?"
    assert _ask(world["a"], q).text == "The tuition fee for CSE (merit quota) is ₹1,10,000 per year. [1]"
    assert _ask(world["b"], q).text == "The tuition fee for CSE (merit quota) is ₹1 per year. [1]"
    assert "₹2 per year" in _ask(world["b"], "How much is the single AC room?").text


def test_postgres_types_come_through_dates_currencies_and_lists(world):
    assert _ask(world["a"], "When is management quota counselling?").text == (
        "Management quota counselling: 8 to 12 June 2027. [1]"
    )
    assert _ask(world["a"], "What is the tuition fee for CSE for NRI students?").text == (
        "The tuition fee for CSE (NRI / foreign national quota) is USD 6,000 per year. [1]"
    )
    seats = _ask(world["a"], "How many seats are there in ECE?")
    assert seats.text == "ECE has 120 seats in total. [1]"
    assert seats.citations[0].source_name == "Admission database"


def test_a_tenant_with_no_rows_falls_back_to_the_documents(world):
    assert _ask(uuid.uuid4(), "What is the tuition fee for CSE under merit?") is None


def test_without_the_password_the_tools_are_off(world):
    llm = FakeLLM()
    a = tool_answers.try_tool_answer(
        _live(password=None), llm, _tenant(world["a"]), "What is the tuition fee for CSE under merit?"
    )
    assert a is None and llm.calls == 0


def test_a_wrong_password_falls_back_instead_of_crashing(world):
    a = tool_answers.try_tool_answer(
        _live(password="wrong_password_0123456789"), FakeLLM(), _tenant(world["a"]),
        "What is the tuition fee for CSE under merit?",
    )
    assert a is None


def test_second_lock_a_query_for_another_tenant_returns_nothing(ro, world):
    """Even if a query forgot its own tenant filter or named the wrong tenant, row-level security
    shows the current tenant's rows only."""
    q = ParsedCall(tool="get_tuition_fee", args={"programme": "CSE", "quota": "merit"})
    with tenant_connection(ro, world["a"]) as conn:
        assert run_tool(conn, world["b"], q).rows == []
        assert run_tool(conn, world["a"], q).rows[0]["amount"] == 110000

# ------------------------------------------------------------------ enable_tools_login script


def _script(*args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": PG_URL}
    env.pop("TOOLS_DB_PASSWORD", None)
    return subprocess.run(
        [sys.executable, "-m", "scripts.enable_tools_login", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )


def test_enable_script_sets_a_password_writes_env_and_login_works(world, ro_url, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"\xef\xbb\xbfAPP_ENV=prod\r\nSECRET_KEY=abc")
    done = _script("--write-env", str(env_file))
    assert done.returncode == 0, done.stderr + done.stdout
    assert "Login check: OK" in done.stdout
    data = env_file.read_bytes()
    assert data.startswith(b"\xef\xbb\xbfAPP_ENV=prod\r\nSECRET_KEY=abc\r\nTOOLS_DB_PASSWORD=")
    password = data.rsplit(b"TOOLS_DB_PASSWORD=", 1)[1].strip().decode()
    assert password not in done.stdout  # saved to the file, not echoed
    engine = create_engine(ro_url.set(password=password))
    with engine.connect() as c:
        assert c.execute(text("SELECT 1")).scalar() == 1
    engine.dispose()
    # the test password no longer works: the script replaced it
    old = create_engine(ro_url)
    with pytest.raises(DBAPIError):
        old.connect()
    old.dispose()


def test_enable_script_off_switch_disables_login(world, ro_url, admin):
    done = _script("--off")
    assert done.returncode == 0, done.stderr + done.stdout
    engine = create_engine(ro_url.set(password=PASSWORD))
    with pytest.raises(DBAPIError):
        engine.connect()
    engine.dispose()
    with admin.begin() as c:  # leave the module's fixtures as they were
        c.execute(text(f"ALTER ROLE {TOOLS_DB_ROLE} LOGIN PASSWORD '{PASSWORD}'"))


def test_enable_script_rejects_a_weak_password(world):
    done = _script("--password", "short")
    assert done.returncode == 1
    assert "16+ characters" in done.stderr


# ------------------------------------------------------------------ the migration itself


def test_downgrade_and_upgrade_again_work_and_regrant(admin, ro_url):
    down = _alembic("downgrade", "0003")
    assert down.returncode == 0, down.stderr[-3000:]
    with admin.connect() as c:
        tables = {r[0] for r in c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))}
        assert not (set(FACT_TABLES) & tables)
        assert c.execute(text("SELECT count(*) FROM pg_policies")).scalar() == 0
    up = _alembic("upgrade", "head")  # the role may still exist: must not fail
    assert up.returncode == 0, up.stderr[-3000:]
    with admin.begin() as c:
        c.execute(text(f"ALTER ROLE {TOOLS_DB_ROLE} LOGIN PASSWORD '{PASSWORD}'"))
        c.execute(text("SELECT 1"))
    engine = create_engine(ro_url)
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM tuition_fees")).scalar() == 0  # no tenant
    engine.dispose()


def test_migration_still_succeeds_when_the_user_may_not_manage_roles(admin):
    """A hosted database user without CREATEROLE must not break app start-up: the tables arrive,
    the role part is skipped with a warning."""
    with admin.connect() as c:
        if not c.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
            pytest.skip("needs a superuser to set up the restricted user")
    db, user = "adm_nopriv_test", "adm_nopriv_user"
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {db}"))
        c.execute(text(f"DROP ROLE IF EXISTS {user}"))
        c.execute(text(f"CREATE ROLE {user} LOGIN PASSWORD 'pw_0123456789abcdef'"))
        c.execute(text(f"CREATE DATABASE {db} OWNER {user}"))
    try:
        root = make_url(PG_URL)
        setup = create_engine(root.set(database=db))
        with setup.begin() as c:
            c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        setup.dispose()
        url = root.set(username=user, password="pw_0123456789abcdef", database=db)
        done = _alembic("upgrade", "head", url=url.render_as_string(hide_password=False))
        assert done.returncode == 0, done.stderr[-3000:]
        engine = create_engine(url)
        with engine.connect() as c:
            names = {r[0] for r in c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))}
        engine.dispose()
        assert set(FACT_TABLES) <= names
    finally:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {db}"))
            c.execute(text(f"DROP ROLE IF EXISTS {user}"))
