"""Connection to the database as the read-only role (Phase 6, step 3).

The role (`admission_tools_ro`, created by migration 0004) can only SELECT from the four fact
tables, and Postgres row-level security shows it one tenant's rows per transaction. Nothing here
writes SQL for the model: the approved query templates (next step) run through
`tenant_connection`, which is the only way this module hands out a connection.

Tools are OFF (engine() returns None) until a password is configured, see
scripts/enable_tools_login.py.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine, text

from app.core.config import Settings, get_settings

_engines: dict[str, Engine] = {}


def tools_engine(settings: Settings | None = None) -> Engine | None:
    """The engine for the read-only role, or None when database tools are switched off."""
    settings = settings or get_settings()
    url = settings.tools_url()
    if url is None:
        return None
    if not url.startswith("postgresql"):
        raise RuntimeError("Database tools need Postgres (row-level security).")
    if url not in _engines:
        _engines[url] = create_engine(
            url,
            pool_size=2,
            max_overflow=2,
            pool_pre_ping=True,
            connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
        )
    return _engines[url]


@contextmanager
def tenant_connection(engine: Engine, tenant_id: uuid.UUID) -> Iterator[Connection]:
    """One read-only transaction in which only `tenant_id`'s rows are visible.

    The setting is local to the transaction (set_config(..., true)), so a pooled connection never
    carries one tenant's id into the next request.
    """
    with engine.connect() as conn, conn.begin():
        conn.execute(text("SET TRANSACTION READ ONLY"))
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        yield conn
