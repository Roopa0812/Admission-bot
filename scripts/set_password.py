"""Create a staff account or reset its password (use this if you lost the seeded owner password).

    python -m scripts.set_password --email admin@demo-college.test
    python -m scripts.set_password --email new@demo-college.test --role admin --create

The password is asked for without echoing it. It needs at least 10 characters.
"""

import argparse
import getpass

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import Tenant, User
from app.db.session import SessionLocal
from app.services import accounts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--tenant", default="demo-college")
    ap.add_argument("--role", default="owner", choices=["owner", "admin", "staff"])
    ap.add_argument("--create", action="store_true", help="create the account if it is missing")
    ap.add_argument("--password", default=None, help="avoid: it stays in your shell history")
    args = ap.parse_args()

    settings = get_settings()
    password = args.password or getpass.getpass("New password: ")
    if not args.password and getpass.getpass("Repeat password: ") != password:
        print("The two passwords differ.")
        return 1
    try:
        email = accounts.normalize_email(args.email)
        accounts.validate_password(password, email, settings)
    except accounts.AccountError as e:
        print(e)
        return 1

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            if not args.create:
                print(f"No account for {email}. Add --create to make one.")
                return 1
            tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant))
            if tenant is None:
                print(f"Tenant '{args.tenant}' not found. Run: python -m scripts.seed_demo")
                return 1
            accounts.create_user(db, tenant, email, password, args.role, settings)
            print(f"Created {args.role} account {email}.")
        else:
            user.password_hash = hash_password(password)
            user.is_active = True
            db.commit()
            print(f"Password updated for {email} (all old logins are signed out).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
