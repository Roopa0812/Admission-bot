"""Who is calling a staff endpoint, and what may they do? (Phase 8)

Two ways in:
  1. Authorization: Bearer <access token>   (real login, any APP_ENV)
  2. X-Admin-Key: <ADMIN_API_KEY>           (DEV ONLY: treated as an owner, handy for curl/scripts)

Roles are ranked staff < admin < owner. Staff can read; admins also change the knowledge base and
settings; owners also manage admins and owners. A staff member of institution A can never reach
institution B: a mismatch answers 404, exactly like an unknown institution.
"""

import secrets
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import admin_key_header
from app.core.config import Settings, get_settings
from app.core.jwtauth import AuthError, decode, password_fingerprint
from app.db.models import Role, Tenant, User
from app.db.session import get_db

bearer_scheme = HTTPBearer(
    auto_error=False, description="Access token from POST /api/v1/auth/login"
)

RANK = {Role.staff.value: 1, Role.admin.value: 2, Role.owner.value: 3}


@dataclass
class Principal:
    tenant: Tenant
    role: str
    user: User | None  # None when the dev X-Admin-Key was used


def unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def user_from_token(db: Session, token: str, settings: Settings) -> User:
    try:
        claims = decode(token, "access", settings.secret_key)
    except AuthError as e:
        raise unauthorized(e.message) from e
    return load_user(db, claims)


def load_user(db: Session, claims: dict) -> User:
    user = db.get(User, uuid.UUID(claims["sub"]))
    if (
        user is None
        or not user.is_active
        or str(user.tenant_id) != claims["tid"]
        or claims["pv"] != password_fingerprint(user)  # password changed since this token
    ):
        raise unauthorized("Invalid or expired token")
    tenant = db.get(Tenant, user.tenant_id)
    if tenant is None or not tenant.is_active:
        raise unauthorized("Invalid or expired token")
    return user


def current_user(
    creds: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    if creds is None:
        raise unauthorized()
    return user_from_token(db, creds.credentials, settings)


def get_principal(
    tenant_slug: str,
    creds: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    x_admin_key: str | None = Security(admin_key_header),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Principal:
    user: User | None = None
    role = ""
    if creds is not None:
        user = user_from_token(db, creds.credentials, settings)
        role = user.role
    elif x_admin_key is not None:
        expected = settings.admin_api_key
        if not (
            settings.app_env == "dev" and expected and secrets.compare_digest(x_admin_key, expected)
        ):
            raise unauthorized("Missing or invalid X-Admin-Key header")
        role = Role.owner.value
    else:
        raise unauthorized()

    tenant = db.scalar(select(Tenant).where(Tenant.slug == tenant_slug, Tenant.is_active))
    if tenant is None or (user is not None and user.tenant_id != tenant.id):
        raise HTTPException(status_code=404, detail="Unknown institution")
    return Principal(tenant=tenant, role=role, user=user)


def require_role(minimum: str):
    """Dependency factory: require_role("admin") lets admins and owners through."""

    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if RANK.get(principal.role, 0) < RANK[minimum]:
            raise HTTPException(
                status_code=403,
                detail=f"Your role ({principal.role}) cannot do this. Needs {minimum} or higher.",
            )
        return principal

    return dependency
