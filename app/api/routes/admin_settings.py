"""Bot settings for the dashboard: name, greeting, contact email, languages, allowed websites."""

import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.api.auth import Principal, require_role
from app.db.session import get_db
from app.services.accounts import EMAIL_RE

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}/settings",
    tags=["admin: bot settings"],
    dependencies=[Depends(require_role("staff"))],
)

LANGUAGES = {"en", "ta", "hi"}


class SettingsOut(BaseModel):
    institution_name: str
    institution_type: str
    site_key: str
    bot_name: str
    welcome_message: str
    escalation_email: str | None
    languages: list[str]
    allowed_origins: list[str]


def _out(t) -> SettingsOut:
    cfg = t.settings or {}
    return SettingsOut(
        institution_name=t.name,
        institution_type=t.institution_type,
        site_key=t.site_key,
        bot_name=cfg.get("bot_name", "Admission Assistant"),
        welcome_message=cfg.get(
            "welcome_message", f"Hi! Ask me anything about admissions at {t.name}."
        ),
        escalation_email=cfg.get("escalation_email"),
        languages=cfg.get("languages", ["en"]),
        allowed_origins=list(t.allowed_domains or []),
    )


@router.get("", response_model=SettingsOut)
def get_settings_view(principal: Principal = Depends(require_role("staff"))) -> SettingsOut:
    return _out(principal.tenant)


class SettingsIn(BaseModel):
    institution_name: str | None = Field(default=None, min_length=2, max_length=200)
    bot_name: str | None = Field(default=None, min_length=1, max_length=60)
    welcome_message: str | None = Field(default=None, min_length=1, max_length=300)
    escalation_email: str | None = Field(default=None, max_length=254)
    languages: list[str] | None = None
    allowed_origins: list[str] | None = Field(default=None, max_length=20)

    @field_validator("escalation_email")
    @classmethod
    def _email(cls, v):
        if v is not None and v != "" and not EMAIL_RE.match(v):
            raise ValueError("escalation_email must be a valid email address")
        return v

    @field_validator("languages")
    @classmethod
    def _langs(cls, v):
        if v is not None and (not v or not set(v) <= LANGUAGES):
            raise ValueError(f"languages must be a non-empty subset of {sorted(LANGUAGES)}")
        return v

    @field_validator("allowed_origins")
    @classmethod
    def _origins(cls, v):
        if v is None:
            return v
        clean = []
        for o in v:
            p = urlsplit(o.strip())
            ok = p.scheme in ("http", "https") and p.hostname and p.path in ("", "/")
            if not ok or p.query or p.fragment or p.username:
                raise ValueError(f"'{o}' is not an origin like https://www.college.edu")
            if not re.fullmatch(r"[a-z0-9.\-]+", p.hostname):
                raise ValueError(f"'{o}' has an invalid host name")
            clean.append(f"{p.scheme}://{p.netloc}".lower())
        return list(dict.fromkeys(clean))


@router.put("", response_model=SettingsOut)
def update_settings(
    body: SettingsIn,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> SettingsOut:
    t = principal.tenant
    data = body.model_dump(exclude_unset=True)
    cfg = dict(t.settings or {})  # keeps unrelated keys such as verified "domains"
    for key in ("bot_name", "welcome_message", "languages"):
        if data.get(key) is not None:
            cfg[key] = data[key]
    if "escalation_email" in data:
        if data["escalation_email"]:
            cfg["escalation_email"] = data["escalation_email"]
        else:
            cfg.pop("escalation_email", None)
    t.settings = cfg  # reassign: JSON columns do not notice in-place changes
    if data.get("allowed_origins") is not None:
        t.allowed_domains = data["allowed_origins"]
    if data.get("institution_name") is not None:
        if principal.role != "owner":
            raise HTTPException(status_code=403, detail="Only an owner can rename the institution.")
        t.name = data["institution_name"].strip()
    db.commit()
    return _out(t)
