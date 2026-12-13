"""Create a demo tenant and an owner account (safe to run more than once).

Run from the project root:
    python -m scripts.seed_demo
    python -m scripts.seed_demo --password "MyStrongPass#1"
"""

import argparse
import secrets

from sqlalchemy import select

from app.core.security import hash_password, new_site_key
from app.db.models import InstitutionType, Role, Tenant, User
from app.db.session import SessionLocal

SLUG = "demo-college"
EMAIL = "admin@demo-college.test"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--password", default=None, help="Owner password (random if omitted)")
    args = parser.parse_args()

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == SLUG))
        if tenant is None:
            tenant = Tenant(
                slug=SLUG,
                name="My College",  # change it in the dashboard: Settings > Institution name
                institution_type=InstitutionType.college.value,
                site_key=new_site_key(),
                allowed_domains=["http://localhost:3000", "http://localhost:8501"],
                settings={
                    "bot_name": "Admit Buddy",
                    "welcome_message": (
                        "Hi! I can help with courses, fees, documents and deadlines."
                    ),
                    "languages": ["en", "ta", "hi"],
                    "escalation_email": "admissions@demo-college.test",
                },
            )
            db.add(tenant)
            db.flush()
            print(f"Created tenant: {tenant.name}")
        else:
            print(f"Tenant already exists: {tenant.name}")

        user = db.scalar(select(User).where(User.email == EMAIL))
        if user is None:
            password = args.password or secrets.token_urlsafe(12)
            db.add(
                User(
                    tenant_id=tenant.id,
                    email=EMAIL,
                    password_hash=hash_password(password),
                    role=Role.owner.value,
                )
            )
            print(f"Created owner: {EMAIL}  password: {password}  (save it now)")
        else:
            print(f"Owner already exists: {EMAIL}")

        db.commit()
        print(f"\nSite key (public): {tenant.site_key}")
        print(f"Try: http://localhost:8000/api/v1/public/{tenant.site_key}/config")


if __name__ == "__main__":
    main()
