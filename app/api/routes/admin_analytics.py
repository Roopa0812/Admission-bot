"""Staff analytics: what applicants ask about and how well the bot answers (Phase 10).

Any signed-in staff role can read it. Numbers cover one tenant and only the chats still stored.
"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.auth import require_role
from app.api.deps import get_tenant
from app.db.models import Tenant
from app.db.session import get_db
from app.services import analytics

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}",
    tags=["admin: analytics"],
    dependencies=[Depends(require_role("staff"))],
)


class TopicCount(BaseModel):
    topic: str
    label: str
    count: int


class SourceSplit(BaseModel):
    database: int
    documents: int
    not_answered: int


class ReasonCount(BaseModel):
    reason: str
    count: int


class AnalyticsOut(BaseModel):
    days: int
    since: str
    total_questions: int
    by_topic: list[TopicCount]
    by_source: SourceSplit
    unanswered_by_reason: list[ReasonCount]
    truncated: bool
    topics_are_estimates: bool


@router.get("/analytics", response_model=AnalyticsOut)
def get_analytics(
    days: int = Query(30, ge=1, le=365),
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
) -> dict:
    return analytics.build_report(db, tenant, days)
