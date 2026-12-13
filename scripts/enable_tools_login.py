"""Switch the read-only database role on (or off) for the approved database tools.

The role `admission_tools_ro` is created by migration 0004 WITHOUT a way to log in. This script
gives it a random password and prints (or, with --write-env, saves) the line the app needs:

    TOOLS_DB_PASSWORD=...

Run it on your computer from the project folder (it reaches the database on localhost:5433):

    python -m scripts.enable_tools_login --write-env .env
    docker compose up -d            # the app picks the new .env line up

    python -m scripts.enable_tools_login --off        # login disabled again, tools off
"""

import argparse
import re
import secrets
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

from app.core.config import TOOLS_DB_ROLE, Settings, get_settings

_SAFE = re.compile(r"^[A-Za-z0-9_-]{16,}$")  # safe to place inside the SQL string below
KEY = "TOOLS_DB_PASSWORD"


def upsert_env_line(path: Path, key: str, value: str | None) -> None:
    """Set (or, with value None, remove) one KEY=value line in a .env file.

    Works on raw bytes so a UTF-8 BOM, Windows (CRLF) line endings and a missing final newline
    are all kept exactly as they were; other lines are never touched.
    """
    raw = path.read_bytes() if path.exists() else b""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    body = raw[len(bom):]
    eol = b"\r\n" if b"\r\n" in body else b"\n"
    lines = body.splitlines()
    wanted = re.compile(rb"^\s*" + re.escape(key.encode()) + rb"\s*=")
    kept = [ln for ln in lines if not wanted.match(ln)]
    if value is not None:
        kept.append(f"{key}={value}".encode())
    out = bom + eol.join(kept) + (eol if kept else b"")
    path.write_bytes(out)


def _role_exists(conn) -> bool:
    return bool(
        conn.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": TOOLS_DB_ROLE}
        ).scalar()
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--off", action="store_true", help="disable the login again")
    parser.add_argument("--write-env", metavar="FILE", help="save the line into this .env file")
    parser.add_argument("--password", help="use this password instead of a random one")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.database_url.startswith("postgresql"):
        print("This needs the Postgres database (DATABASE_URL).", file=sys.stderr)
        return 1

    password = None if args.off else (args.password or secrets.token_urlsafe(24))
    if password is not None and not _SAFE.match(password):
        print("The password must be 16+ characters of letters, digits, _ or -.", file=sys.stderr)
        return 1

    engine = create_engine(settings.database_url, connect_args={"connect_timeout": 5})
    try:
        with engine.begin() as conn:
            if not _role_exists(conn):
                print(
                    f"The role {TOOLS_DB_ROLE} does not exist. Start the app once so migration "
                    "0004 runs (docker compose up -d --build), then try again.",
                    file=sys.stderr,
                )
                return 1
            if password is None:
                conn.execute(text(f"ALTER ROLE {TOOLS_DB_ROLE} NOLOGIN PASSWORD NULL"))
            else:
                conn.execute(text(f"ALTER ROLE {TOOLS_DB_ROLE} LOGIN PASSWORD '{password}'"))
    finally:
        engine.dispose()

    if args.write_env:
        upsert_env_line(Path(args.write_env), KEY, password)
        print(f"{'Removed' if password is None else 'Saved'} {KEY} in {args.write_env}")
    elif password is not None:
        print(f"Add this line to your .env:\n\n{KEY}={password}\n")

    if password is None:
        print("Database tools are OFF (the role cannot log in).")
        return 0

    # Prove it works: log in as the role and read one table.
    check = Settings(database_url=settings.database_url, tools_db_password=password)
    probe = create_engine(check.tools_url(), connect_args={"connect_timeout": 5})
    try:
        with probe.connect() as conn:
            conn.execute(text("SELECT 1 FROM tuition_fees LIMIT 1")).all()
        login_ok, error = True, ""
    except Exception as e:  # noqa: BLE001 - report, do not crash
        login_ok, error = False, type(e).__name__
    finally:
        probe.dispose()
    if not login_ok:
        print(f"Login check FAILED: {error}. The password was set, but the role "
              "could not connect from here.", file=sys.stderr)
        return 1
    print("Login check: OK (the read-only role can connect and read).")
    print("Next: docker compose up -d   (so the app container reads the new .env)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
