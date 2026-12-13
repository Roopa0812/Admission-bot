"""Staff accounts of one institution. Admins manage staff; owners manage everyone."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import Principal, require_role
from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.db.models import Role, User
from app.db.session import get_db
from app.services import accounts

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}/users",
    tags=["admin: staff accounts"],
    dependencies=[Depends(require_role("admin"))],
)


class StaffOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    is_active: bool
    created_at: datetime


def _out(u: User) -> StaffOut:
    return StaffOut(
        id=u.id, email=u.email, role=u.role, is_active=u.is_active, created_at=u.created_at
    )


def _fail(e: accounts.AccountError):
    raise HTTPException(status_code=e.status_code, detail=str(e)) from e


def _target(db: Session, principal: Principal, user_id: uuid.UUID) -> User:
    user = db.scalar(select(User).where(User.id == user_id, User.tenant_id == principal.tenant.id))
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.get("", response_model=list[StaffOut])
def list_users(
    principal: Principal = Depends(require_role("admin")), db: Session = Depends(get_db)
) -> list[StaffOut]:
    rows = db.scalars(
        select(User).where(User.tenant_id == principal.tenant.id).order_by(User.created_at)
    )
    return [_out(u) for u in rows]


class CreateIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    role: str = Role.staff.value


@router.post("", response_model=StaffOut, status_code=201)
def create_user(
    body: CreateIn,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StaffOut:
    if not accounts.can_assign(principal.role, body.role):
        raise HTTPException(status_code=403, detail=f"Your role cannot create a '{body.role}'.")
    try:
        return _out(
            accounts.create_user(
                db, principal.tenant, body.email, body.password, body.role, settings
            )
        )
    except accounts.AccountError as e:
        _fail(e)


class UpdateIn(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    new_password: str | None = Field(default=None, max_length=200)  # reset someone's password


@router.patch("/{user_id}", response_model=StaffOut)
def update_user(
    user_id: uuid.UUID,
    body: UpdateIn,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StaffOut:
    target = _target(db, principal, user_id)
    if principal.user is not None and principal.user.id == target.id:
        raise HTTPException(
            status_code=403, detail="You cannot change your own role or status. Ask an owner."
        )
    if not accounts.can_manage(principal.role, target.role):
        raise HTTPException(status_code=403, detail="Your role cannot manage this account.")
    new_role = body.role or target.role
    new_active = target.is_active if body.is_active is None else body.is_active
    if new_role != target.role and not accounts.can_assign(principal.role, new_role):
        raise HTTPException(status_code=403, detail=f"Your role cannot assign '{new_role}'.")
    try:
        if new_role not in accounts.ROLES:
            raise accounts.AccountError("Unknown role.", 422)
        accounts.check_last_owner(db, principal.tenant, target, new_role, new_active)
        if body.new_password is not None:
            accounts.validate_password(body.new_password, target.email, settings)
            target.password_hash = hash_password(body.new_password)  # signs them out everywhere
    except accounts.AccountError as e:
        _fail(e)
    target.role, target.is_active = new_role, new_active
    db.commit()
    return _out(target)


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: uuid.UUID,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> None:
    target = _target(db, principal, user_id)
    if principal.user is not None and principal.user.id == target.id:
        raise HTTPException(status_code=403, detail="You cannot delete your own account.")
    if not accounts.can_manage(principal.role, target.role):
        raise HTTPException(status_code=403, detail="Your role cannot manage this account.")
    try:
        accounts.check_last_owner(db, principal.tenant, target, "deleted", False)
    except accounts.AccountError as e:
        _fail(e)
    db.delete(target)
    db.commit()
