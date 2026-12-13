"""Staff view of public conversations: what applicants ask, and what the bot could not answer.

Any signed-in staff role can read these.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.auth import require_role
from app.api.deps import get_tenant
from app.db.models import ChatMessage, ChatSession, Tenant
from app.db.session import get_db

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}",
    tags=["admin: conversations"],
    dependencies=[Depends(require_role("staff"))],
)


class ConversationOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_active_at: datetime
    message_count: int
    escalated: bool
    handoff: dict | None
    first_question: str | None


@router.get("/conversations", response_model=list[ConversationOut])
def list_conversations(
    escalated: bool | None = None,
    limit: int = 50,
    tenant: Tenant = Depends(get_tenant),
    db: Session = Depends(get_db),
) -> list[ConversationOut]:
    stmt = select(ChatSession).where(ChatSession.tenant_id == tenant.id)
    if escalated is not None:
        stmt = stmt.where(ChatSession.escalated == escalated)
    sessions = db.scalars(
        stmt.order_by(ChatSession.last_active_at.desc()).limit(max(1, min(limit, 200)))
    ).all()
    out = []
    for s in sessions:
        count = db.scalar(
            select(func.count(ChatMessage.id)).where(
                ChatMessage.session_id == s.id, ChatMessage.tenant_id == tenant.id
            )
        )
        first = db.scalar(
            select(ChatMessage.content)
            .where(
                ChatMessage.session_id == s.id,
                ChatMessage.tenant_id == tenant.id,
                ChatMessage.role == "user",
            )
            .order_by(ChatMessage.created_at)
            .limit(1)
        )
        out.append(
            ConversationOut(
                id=s.id,
                created_at=s.created_at,
                last_active_at=s.last_active_at,
                message_count=count,
                escalated=s.escalated,
                handoff=(s.meta or {}).get("handoff"),
                first_question=first,
            )
        )
    return out


class TurnOut(BaseModel):
    role: str
    content: str
    sources: list
    confidence: float | None
    created_at: datetime


@router.get("/conversations/{session_id}", response_model=list[TurnOut])
def conversation(
    session_id: uuid.UUID, tenant: Tenant = Depends(get_tenant), db: Session = Depends(get_db)
) -> list[TurnOut]:
    session = db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.tenant_id == tenant.id)
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session.id, ChatMessage.tenant_id == tenant.id)
        .order_by(ChatMessage.created_at)
    ).all()
    return [
        TurnOut(
            role=m.role,
            content=m.content,
            sources=m.sources or [],
            confidence=m.confidence,
            created_at=m.created_at,
        )
        for m in rows
    ]


class UnansweredOut(BaseModel):
    question: str
    reason: str | None
    at: str


@router.get("/unanswered", response_model=list[UnansweredOut])
def unanswered_questions(
    limit: int = 100, tenant: Tenant = Depends(get_tenant), db: Session = Depends(get_db)
) -> list[UnansweredOut]:
    """Questions the bot declined: the knowledge gaps to fix by uploading better documents."""
    sessions = db.scalars(
        select(ChatSession)
        .where(ChatSession.tenant_id == tenant.id, ChatSession.escalated.is_(True))
        .order_by(ChatSession.last_active_at.desc())
        .limit(200)
    ).all()
    items = [
        UnansweredOut(question=e["question"], reason=e.get("reason"), at=e["at"])
        for s in sessions
        for e in (s.meta or {}).get("escalations", [])
    ]
    items.sort(key=lambda i: i.at, reverse=True)
    return items[: max(1, min(limit, 500))]
