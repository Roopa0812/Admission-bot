"""Load Demo College's fees, seats, dates and hostel fees into the tool tables (Phase 6, step 3).

Safe to run more than once (rows are updated, not duplicated). Needs the demo tenant first
(python -m scripts.seed_demo) and migration 0004 (the app container runs it at start-up).

    docker compose exec app python -m scripts.load_demo_data
"""

import sys

from sqlalchemy import select

from app.db.models import Tenant
from app.db.session import SessionLocal
from app.services.tool_answers import TENANT_SWITCH
from app.tools.demo_data import load_demo_data

SLUG = "demo-college"


def main() -> int:
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == SLUG))
        if tenant is None:
            print(
                f"No tenant '{SLUG}' yet. Run first: python -m scripts.seed_demo", file=sys.stderr
            )
            return 1
        added = load_demo_data(db, tenant.id)
        cfg = dict(tenant.settings or {})
        cfg[TENANT_SWITCH] = True  # this tenant may answer from the database tools
        tenant.settings = cfg  # reassign: JSON columns do not notice in-place changes
        db.commit()
    for table, n in added.items():
        print(f"{table:16} {n} new row(s)")
    print(f"Tenant switch {TENANT_SWITCH} = true.")
    print("Done. Running this again only refreshes the rows.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
