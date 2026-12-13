"""Staff accounts: validation and the who-may-manage-whom rules."""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import hash_password
from app.db.models import Role, Tenant, User

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ROLES = {r.value for r in Role}


class AccountError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise AccountError("Please enter a valid email address.", 422)
    return email


def validate_password(password: str, email: str, settings: Settings) -> None:
    if len(password) < settings.min_password_length:
        raise AccountError(
            f"Password must be at least {settings.min_password_length} characters.", 422
        )
    if len(password.encode()) > 72:
        raise AccountError("Password must be at most 72 bytes (about 72 characters).", 422)
    if password.lower() == email.lower() or password.strip() == "":
        raise AccountError("Choose a password that is not your email address.", 422)
    if len(set(password)) < 4:
        raise AccountError("Password is too repetitive. Mix letters, digits and symbols.", 422)


def can_assign(actor_role: str, new_role: str) -> bool:
    """Owners assign any role. Admins can only create/manage staff."""
    if actor_role == Role.owner.value:
        return new_role in ROLES
    return actor_role == Role.admin.value and new_role == Role.staff.value


def can_manage(actor_role: str, target_role: str) -> bool:
    if actor_role == Role.owner.value:
        return True
    return actor_role == Role.admin.value and target_role == Role.staff.value


def active_owner_count(db: Session, tenant: Tenant) -> int:
    return db.scalar(
        select(func.count(User.id)).where(
            User.tenant_id == tenant.id, User.role == Role.owner.value, User.is_active.is_(True)
        )
    )


def create_user(
    db: Session, tenant: Tenant, email: str, password: str, role: str, settings: Settings
) -> User:
    email = normalize_email(email)
    if role not in ROLES:
        raise AccountError(f"Role must be one of: {', '.join(sorted(ROLES))}.", 422)
    validate_password(password, email, settings)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise AccountError("An account with this email already exists.", 409)
    user = User(tenant_id=tenant.id, email=email, password_hash=hash_password(password), role=role)
    db.add(user)
    db.commit()
    return user


def check_last_owner(db: Session, tenant: Tenant, target: User, new_role: str, new_active: bool):
    losing_owner = (
        target.role == Role.owner.value
        and target.is_active
        and (new_role != Role.owner.value or not new_active)
    )
    if losing_owner and active_owner_count(db, tenant) <= 1:
        raise AccountError("An institution must keep at least one active owner.", 409)
