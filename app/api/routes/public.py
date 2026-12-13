"""Public (no login) endpoints used by the chat widget."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ApplicationForm, Tenant
from app.db.session import get_db

router = APIRouter(prefix="/api/v1/public", tags=["public"])


class WidgetConfig(BaseModel):
    institution_name: str
    institution_type: str
    bot_name: str
    welcome_message: str
    languages: list[str]
    applications_open: bool = False


@router.get("/{site_key}/config", response_model=WidgetConfig)
def widget_config(site_key: str, db: Session = Depends(get_db)) -> WidgetConfig:
    tenant = db.scalar(select(Tenant).where(Tenant.site_key == site_key, Tenant.is_active))
    if tenant is None:
        raise HTTPException(status_code=404, detail="Unknown site key")
    cfg = tenant.settings or {}
    open_form = db.scalar(
        select(ApplicationForm.id).where(
            ApplicationForm.tenant_id == tenant.id, ApplicationForm.is_enabled.is_(True)
        )
    )
    return WidgetConfig(
        institution_name=tenant.name,
        institution_type=tenant.institution_type,
        bot_name=cfg.get("bot_name", "Admission Assistant"),
        welcome_message=cfg.get(
            "welcome_message", f"Hi! Ask me anything about admissions at {tenant.name}."
        ),
        languages=cfg.get("languages", ["en"]),
        applications_open=open_form is not None,
    )
