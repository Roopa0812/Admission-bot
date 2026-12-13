"""Website sources and domain ownership for institution staff (admin or owner)."""

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import require_role
from app.api.deps import get_fetcher_factory, get_session_factory, get_tenant
from app.api.routes.admin_sources import SourceOut, _to_out
from app.core.config import Settings, get_settings
from app.db.models import Tenant
from app.db.session import get_db
from app.llm.base import LLMProvider
from app.llm.factory import get_llm
from app.services import domains, website

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}",
    tags=["admin: websites"],
    dependencies=[Depends(require_role("admin"))],
)


class DomainIn(BaseModel):
    domain: str = Field(min_length=3, max_length=300, description="e.g. www.college.edu")


@router.post("/domains")
def add_domain(
    body: DomainIn,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Register a domain and get the token to prove you own it."""
    try:
        return domains.add_domain(db, tenant, body.domain, settings)
    except domains.DomainError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.get("/domains")
def list_domains(
    tenant: Tenant = Depends(get_tenant), settings: Settings = Depends(get_settings)
) -> list[dict]:
    return [domains.describe(tenant, d, settings) for d in domains.domains_of(tenant)]


@router.post("/domains/verify")
def verify_domain(
    body: DomainIn,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    fetcher_factory=Depends(get_fetcher_factory),
) -> dict:
    try:
        with fetcher_factory(settings) as fetcher:
            ok, detail = domains.verify_domain(db, tenant, body.domain, settings, fetcher)
    except domains.DomainError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {"domain": domains.normalize_domain(body.domain), "verified": ok, "detail": detail}


class WebsiteIn(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    name: str | None = Field(default=None, max_length=300)
    max_pages: int | None = Field(default=None, ge=1, le=1000)
    refresh_hours: int | None = Field(default=None, ge=0, le=720, description="0 = manual only")


@router.post("/sources/website", response_model=SourceOut, status_code=202)
def add_website(
    body: WebsiteIn,
    background: BackgroundTasks,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
    session_factory=Depends(get_session_factory),
    fetcher_factory=Depends(get_fetcher_factory),
) -> SourceOut:
    try:
        source = website.create_website_source(
            db, tenant, body.url, settings, body.name, body.max_pages, body.refresh_hours
        )
    except website.WebsiteError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    background.add_task(
        website.process_website_source, session_factory, llm, settings, fetcher_factory, source.id
    )
    return _to_out(source)


@router.post("/sources/{source_id}/resync", response_model=SourceOut, status_code=202)
def resync(
    source_id: uuid.UUID,
    background: BackgroundTasks,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
    session_factory=Depends(get_session_factory),
    fetcher_factory=Depends(get_fetcher_factory),
) -> SourceOut:
    try:
        source = website.mark_pending(db, tenant, source_id)
    except website.WebsiteError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    background.add_task(
        website.process_website_source, session_factory, llm, settings, fetcher_factory, source.id
    )
    return _to_out(source)
