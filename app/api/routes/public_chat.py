"""Public chat endpoints. No login: visitors are identified by a site key + signed session token.

Protections: per-institution allowed origins, per-IP and per-session rate limits, message length
caps, a per-session message cap, and a limit on parallel LLM generations.
"""

import ipaddress
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_session_factory
from app.core.config import Settings, get_settings
from app.core.ratelimit import Limiters
from app.db.models import ChatMessage, Tenant
from app.db.session import get_db
from app.llm.base import LLMProvider
from app.llm.factory import get_llm
from app.services import chat

router = APIRouter(prefix="/api/v1/public/{site_key}", tags=["public chat (no login)"])


def get_limiters(request: Request, settings: Settings = Depends(get_settings)) -> Limiters:
    if not hasattr(request.app.state, "limiters"):
        request.app.state.limiters = Limiters(
            settings.rate_limit_ip_per_minute,
            settings.rate_limit_session_per_minute,
            settings.max_concurrent_generations,
            settings.generation_wait_seconds,
        )
    return request.app.state.limiters


def _valid_ip(value: str) -> str | None:
    """Return the address in canonical form, or None for anything that is not an IP address."""
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def client_ip(request: Request, settings: Settings) -> str:
    """The address rate limits are counted against.

    Behind a reverse proxy or a Cloudflare Tunnel every request arrives from the proxy itself, so
    with TRUST_FORWARDED_FOR=true we read the visitor's address from a header instead:
      1. CF-Connecting-IP, set by Cloudflare (a visitor cannot choose it),
      2. otherwise the LAST X-Forwarded-For entry: the one our own proxy appended. The first entry
         is whatever the visitor typed, so trusting it would let anyone dodge the limit.
    Only turn this on when the app is reachable through that proxy and nothing else.
    """
    if settings.trust_forwarded_for:
        cf = _valid_ip(request.headers.get("cf-connecting-ip", ""))
        if cf:
            return cf
        forwarded = request.headers.get("x-forwarded-for", "")
        last = _valid_ip(forwarded.split(",")[-1]) if forwarded else None
        if last:
            return last
    return request.client.host if request.client else "unknown"


def origin_allowed(tenant: Tenant, origin: str | None, settings: Settings) -> bool:
    """Browsers always send Origin on cross-site requests, so this stops other websites from
    embedding an institution's bot. (Scripts can fake it; rate limits cover that case.)"""
    if not origin:
        return True
    origin = origin.rstrip("/").lower()
    if settings.app_env == "dev" and origin.startswith(
        ("http://localhost", "http://127.0.0.1", "https://localhost")
    ):
        return True
    own = settings.public_base_url.rstrip("/").lower()
    if own and origin == own:
        return True  # the hosted chat page / widget iframe served by this very app
    allowed = [d.rstrip("/").lower() for d in (tenant.allowed_domains or [])]
    return origin in allowed


def public_tenant(
    site_key: str,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limiters: Limiters = Depends(get_limiters),
) -> Tenant:
    tenant = db.scalar(select(Tenant).where(Tenant.site_key == site_key, Tenant.is_active))
    if tenant is None:
        raise HTTPException(status_code=404, detail="Unknown site key")
    if not origin_allowed(tenant, request.headers.get("origin"), settings):
        raise HTTPException(status_code=403, detail="This website is not allowed to use this chat")
    retry = limiters.ip.hit(f"{tenant.id}:{client_ip(request, settings)}")
    if retry is not None:
        raise HTTPException(
            status_code=429, detail="Too many requests", headers={"Retry-After": str(retry)}
        )
    return tenant


def _raise(e: chat.ChatError) -> None:
    raise HTTPException(status_code=e.status_code, detail=e.message) from e


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    session_token: str | None = Field(default=None, max_length=1000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message must not be blank")
        return v.strip()


class CitationOut(BaseModel):
    n: int
    source: str
    section: str | None
    page: int | None
    snippet: str
    url: str | None = None


class ChatOut(BaseModel):
    session_token: str
    answer: str
    citations: list[CitationOut]
    escalate: bool
    reason: str | None


def _session_for_chat(
    body: ChatIn,
    x_session_token: str | None,
    db: Session,
    tenant: Tenant,
    settings: Settings,
    limiters: Limiters,
):
    session = chat.resolve_session(db, tenant, body.session_token or x_session_token, settings)
    retry = limiters.session.hit(str(session.id))
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail="You are sending messages too quickly. Please wait a moment.",
            headers={"Retry-After": str(retry)},
        )
    return session


@router.post("/chat", response_model=ChatOut)
def send_message(
    body: ChatIn,
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
    limiters: Limiters = Depends(get_limiters),
    x_session_token: str | None = Header(default=None),
) -> ChatOut:
    """One question, one complete answer. Omit session_token to start a conversation."""
    try:
        session = _session_for_chat(body, x_session_token, db, tenant, settings, limiters)
        answer = chat.handle_message(
            db, llm, settings, limiters.gate, tenant, session, body.message
        )
    except chat.ChatError as e:
        _raise(e)
    return ChatOut(session_token=chat.token_for(session, settings), **chat.answer_payload(answer))


@router.post("/chat/stream")
def stream_message(
    body: ChatIn,
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    llm: LLMProvider = Depends(get_llm),
    settings: Settings = Depends(get_settings),
    limiters: Limiters = Depends(get_limiters),
    session_factory=Depends(get_session_factory),
    x_session_token: str | None = Header(default=None),
) -> StreamingResponse:
    """Same as /chat but streamed as server-sent events: meta, status*, token*, done (or error)."""
    try:
        session = _session_for_chat(body, x_session_token, db, tenant, settings, limiters)
        chat.check_session_limit(db, session, settings)
    except chat.ChatError as e:
        _raise(e)
    events = chat.stream_message(
        session_factory,
        llm,
        settings,
        limiters.gate,
        tenant.id,
        session.id,
        body.message,
        chat.token_for(session, settings),
    )
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class MessageOut(BaseModel):
    role: str
    content: str
    sources: list
    created_at: datetime


@router.get("/history", response_model=list[MessageOut])
def history(
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    x_session_token: str | None = Header(default=None),
) -> list[MessageOut]:
    """Lets the widget restore the conversation after a page refresh."""
    try:
        session = chat.require_session(db, tenant, x_session_token, settings)
    except chat.ChatError as e:
        _raise(e)
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session.id, ChatMessage.tenant_id == tenant.id)
        .order_by(ChatMessage.created_at)
    ).all()
    return [
        MessageOut(role=m.role, content=m.content, sources=m.sources or [], created_at=m.created_at)
        for m in rows
    ]


class HandoffIn(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    contact: str = Field(min_length=5, max_length=120, description="Email or phone number")
    note: str | None = Field(default=None, max_length=500)


@router.post("/escalate", status_code=202)
def request_human(
    body: HandoffIn,
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    x_session_token: str | None = Header(default=None),
) -> dict:
    """The applicant asks for a person to follow up. Staff see it in the conversations list."""
    try:
        session = chat.require_session(db, tenant, x_session_token, settings)
        chat.request_human(db, session, body.name, body.contact, body.note)
    except chat.ChatError as e:
        _raise(e)
    return {"status": "received", "message": "Thank you. The admissions team will contact you."}
