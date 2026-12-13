# Phase 6, step 3: demo database tables and the read-only role

The bot may look up four kinds of facts with approved tools (fees, seats, dates, hostel fees).
This step adds the tables behind them and a database role that can do nothing else.

## What was added

| Piece | What it does |
|---|---|
| migration `0004` | creates `tuition_fees`, `programme_seats`, `admission_dates`, `hostel_fees` (each with `tenant_id`) |
| role `admission_tools_ro` | may only `SELECT` those four tables. No writes, no other tables (users, applications, chunks...), no DDL, cannot log in until you switch it on |
| row-level security | the role sees ONE tenant's rows per transaction (`set_config('app.tenant_id', ...)`); not set = zero rows |
| role defaults | read-only transactions, 5 s statement timeout, 10 s idle-in-transaction timeout, at most 5 connections |
| `scripts/load_demo_data.py` | loads Demo College's numbers (from `intake_and_fees_2027.csv` plus small constants) |
| `scripts/enable_tools_login.py` | gives the role a random password and saves `TOOLS_DB_PASSWORD` into `.env` (keeps BOM and CRLF) |
| `app/tools/readonly_db.py` | `tools_engine()` (None while off) and `tenant_connection()`, the only way a tool will get a connection |

The chat is NOT changed in this step. The tools still do not run; step 4 adds the fixed query
templates that use this connection.

## Why row-level security as well as grants

The templates will always filter by tenant. Row-level security is a second lock behind that: if a
template ever forgets the filter, Postgres still shows only the current tenant's rows. It is a safety net
for template mistakes, not a defence against someone who can run arbitrary SQL (that never happens:
the model only names a tool, and the SQL is fixed).

## Good to know

- A Postgres role belongs to the whole server, not to one database. Dropping the tables
  (`alembic downgrade 0003`) keeps the role if another database still uses it.
- If your database user may not create roles (some hosted databases), the migration still creates the
  tables and prints a warning; the tools just stay off.
- The role can still list table and column NAMES (every Postgres user can read the catalog). It cannot
  read any data outside the four tables.
- NRI fees are stored in USD (`currency` column); everything else is INR. M.Tech and MBA use quota `all`.
- The values are checked against the documents by tests (`test_admission_data.py`), so editing one of
  the documents without updating `app/tools/demo_data.py` fails the test run.

## Switching the tools on or off

    python -m scripts.enable_tools_login --write-env .env     # on (new random password)
    docker compose up -d
    python -m scripts.enable_tools_login --off                # off again

## Tests

`tests/test_admission_data.py` runs everywhere. `tests/test_tools_readonly_pg.py` (77 tests) needs
a real Postgres: set `PG_TEST_URL` (see the file header). It rebuilds the test database with the real
migrations and saves and restores the role's login state, so it never switches off a password you set
for your real database.
