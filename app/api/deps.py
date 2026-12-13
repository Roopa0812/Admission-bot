from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Tenant
from app.db.session import SessionLocal, get_db
from app.services.crawler import SafeFetcher

# Shows an "Authorize" button in Swagger UI (/docs) for entering the key.
admin_key_header = APIKeyHeader(name="X-Admin-Key", auto_error=False)


def get_session_factory() -> sessionmaker:
    """Background jobs open their own DB sessions through this (overridden in tests)."""
    return SessionLocal


def get_fetcher_factory():
    """Builds the web fetcher. Tests override this with a mock transport and fake DNS."""
    return lambda settings: SafeFetcher(settings)


def get_tenant(tenant_slug: str, db: Session = Depends(get_db)) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.slug == tenant_slug, Tenant.is_active))
    if tenant is None:
        raise HTTPException(status_code=404, detail="Unknown institution")
    return tenant
