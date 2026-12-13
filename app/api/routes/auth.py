"""Staff login. Visitors never use these: the public chat needs no account."""

from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import current_user, load_user, unauthorized
from app.api.routes.public_chat import client_ip
from app.core.config import Settings, get_settings
from app.core.jwtauth import AuthError, decode, issue
from app.core.ratelimit import RateLimiter
from app.core.security import hash_password, verify_password
from app.db.models import Tenant, User
from app.db.session import get_db
from app.services import accounts

router = APIRouter(prefix="/api/v1/auth", tags=["staff login"])

BAD_LOGIN = "Incorrect email or password."


@lru_cache
def _dummy_hash() -> str:
    # Checked when the email is unknown, so "no such user" takes as long as "wrong password".
    return hash_password("not-a-real-password")


class AuthLimiters:
    def __init__(self, per_ip: int, per_email: int):
        self.ip = RateLimiter(per_ip)
        self.email = RateLimiter(per_email)


def get_auth_limiters(request: Request, settings: Settings = Depends(get_settings)):
    if not hasattr(request.app.state, "auth_limiters"):
        request.app.state.auth_limiters = AuthLimiters(
            settings.login_per_ip_per_minute, settings.login_per_email_per_minute
        )
    return request.app.state.auth_limiters


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class UserOut(BaseModel):
    id: str
    email: str
    role: str


class TenantOut(BaseModel):
    slug: str
    name: str
    site_key: str


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds until the access token expires
    user: UserOut
    tenant: TenantOut


def _tokens(db: Session, user: User, settings: Settings) -> TokenOut:
    tenant = db.get(Tenant, user.tenant_id)
    access_ttl = settings.jwt_access_minutes * 60
    return TokenOut(
        access_token=issue(user, "access", access_ttl, settings.secret_key),
        refresh_token=issue(
            user, "refresh", settings.jwt_refresh_days * 86400, settings.secret_key
        ),
        expires_in=access_ttl,
        user=UserOut(id=str(user.id), email=user.email, role=user.role),
        tenant=TenantOut(slug=tenant.slug, name=tenant.name, site_key=tenant.site_key),
    )


@router.post("/login", response_model=TokenOut)
def login(
    body: LoginIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limiters: AuthLimiters = Depends(get_auth_limiters),
) -> TokenOut:
    email = body.email.strip().lower()
    retry = limiters.ip.hit(client_ip(request, settings))
    if retry is None:
        retry = limiters.email.hit(email)
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Please wait a minute and try again.",
            headers={"Retry-After": str(retry)},
        )
    user = db.scalar(select(User).where(User.email == email))
    password_ok = verify_password(body.password, user.password_hash if user else _dummy_hash())
    tenant = db.get(Tenant, user.tenant_id) if user else None
    if not (user and password_ok and user.is_active and tenant and tenant.is_active):
        raise unauthorized(BAD_LOGIN)
    return _tokens(db, user, settings)


class RefreshIn(BaseModel):
    refresh_token: str = Field(max_length=2000)


@router.post("/refresh", response_model=TokenOut)
def refresh(
    body: RefreshIn, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> TokenOut:
    try:
        claims = decode(body.refresh_token, "refresh", settings.secret_key)
    except AuthError as e:
        raise unauthorized("Please sign in again.") from e
    user = load_user(db, claims)  # rejects deactivated users and changed passwords
    return _tokens(db, user, settings)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut(id=str(user.id), email=user.email, role=user.role)


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/change-password", response_model=TokenOut)
def change_password(
    body: PasswordIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TokenOut:
    """Signs out every other session (their tokens stop working) and returns fresh tokens."""
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=403, detail="Current password is incorrect.")
    try:
        accounts.validate_password(body.new_password, user.email, settings)
    except accounts.AccountError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    user.password_hash = hash_password(body.new_password)
    db.commit()
    return _tokens(db, user, settings)
