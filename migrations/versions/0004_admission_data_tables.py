"""admission fact tables and the read-only role for approved tools (Phase 6, step 3)

Revision ID: 0004
Revises: 0003

Creates tuition_fees, programme_seats, admission_dates and hostel_fees. On Postgres it also
creates the role `admission_tools_ro` (NOLOGIN until `python -m scripts.enable_tools_login` sets a
password) that may only SELECT from those four tables, and turns on row-level security so that
role sees one tenant's rows at a time (the tenant is set per transaction with
set_config('app.tenant_id', ...); not set = no rows).

If the migrating user may not create roles, the tables are still created, the role part is
skipped with a warning, and the tools simply stay off.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("tuition_fees", "programme_seats", "admission_dates", "hostel_fees")

# Keep in sync with TOOLS_DB_ROLE in app/core/config.py (a test checks that).
_GRANTS = """
DO $do$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'admission_tools_ro') THEN
    CREATE ROLE admission_tools_ro NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
      NOBYPASSRLS CONNECTION LIMIT 5;
  END IF;
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO admission_tools_ro', current_database());
  GRANT USAGE ON SCHEMA public TO admission_tools_ro;
  GRANT SELECT ON tuition_fees, programme_seats, admission_dates, hostel_fees
    TO admission_tools_ro;
  ALTER ROLE admission_tools_ro SET default_transaction_read_only = on;
  ALTER ROLE admission_tools_ro SET statement_timeout = '5s';
  ALTER ROLE admission_tools_ro SET idle_in_transaction_session_timeout = '10s';
{policies}
EXCEPTION WHEN insufficient_privilege THEN
  RAISE WARNING 'admission_tools_ro was not created (no permission to create roles): database tools stay off';
END
$do$;
"""

_POLICY = """  ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
  CREATE POLICY tenant_isolation ON {t} FOR SELECT TO admission_tools_ro
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);"""

_REVOKE = """
DO $do$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'admission_tools_ro') THEN
    EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM admission_tools_ro', current_database());
    REVOKE USAGE ON SCHEMA public FROM admission_tools_ro;
    BEGIN
      DROP ROLE admission_tools_ro;
    EXCEPTION WHEN dependent_objects_still_exist THEN
      RAISE NOTICE 'admission_tools_ro is still used by another database and was kept';
    END;
  END IF;
EXCEPTION WHEN insufficient_privilege THEN
  RAISE WARNING 'admission_tools_ro could not be removed (no permission)';
END
$do$;
"""


def _tenant_fk() -> sa.Column:
    return sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "tuition_fees",
        sa.Column("id", sa.Uuid(), nullable=False),
        _tenant_fk(),
        sa.Column("programme", sa.String(length=40), nullable=False),
        sa.Column("quota", sa.String(length=20), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id", "programme", "quota", name="uq_tuition_fees_tenant_prog_quota"
        ),
    )
    op.create_table(
        "programme_seats",
        sa.Column("id", sa.Uuid(), nullable=False),
        _tenant_fk(),
        sa.Column("programme", sa.String(length=40), nullable=False),
        sa.Column("seats", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "programme", name="uq_programme_seats_tenant_prog"),
    )
    op.create_table(
        "admission_dates",
        sa.Column("id", sa.Uuid(), nullable=False),
        _tenant_fk(),
        sa.Column("event", sa.String(length=40), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "event", name="uq_admission_dates_tenant_event"),
    )
    op.create_table(
        "hostel_fees",
        sa.Column("id", sa.Uuid(), nullable=False),
        _tenant_fk(),
        sa.Column("room_type", sa.String(length=30), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("includes", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "room_type", name="uq_hostel_fees_tenant_room"),
    )

    if op.get_bind().dialect.name == "postgresql":
        policies = "\n".join(_POLICY.format(t=t) for t in TABLES)
        op.execute(_GRANTS.replace("{policies}", policies))


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_REVOKE)
