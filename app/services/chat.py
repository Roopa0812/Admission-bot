"""Anonymous chat sessions: create, resume, remember, answer, stream, escalate to a human."""

import json
import logging
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.ratelimit import Busy, GenerationGate
from app.core.tokens import TokenError, issue_token, verify_token
from app.db.models import ChatMessage, ChatSession, MessageRole, Tenant
from app.llm.base import LLMProvider
from app.services import answering, shortcuts, tool_answers
from app.services.answering import Answer
from app.services.language import detect_language

log = logging.getLogger(__name__)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+?[0-9][0-9 \-]{6,18}$")


STATUS_SEARCHING = "Searching the admission documents..."
STATUS_WRITING = "Writing the answer..."


class ChatError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.message, self.status_code = message, status_code


# ---------------------------------------------------------------- sessions
def create_session(db: Session, tenant: Tenant) -> ChatSession:
    session = ChatSession(tenant_id=tenant.id, language="en", meta={})
    db.add(session)
    db.commit()
    return session


def token_for(session: ChatSession, settings: Settings) -> str:
    return issue_token(
        session.id, session.tenant_id, settings.secret_key, settings.session_ttl_hours * 3600
    )


def resolve_session(
    db: Session, tenant: Tenant, token: str | None, settings: Settings
) -> ChatSession:
    """Existing session for a valid token, or a brand new one when no token is given."""
    if not token:
        return create_session(db, tenant)
    try:
        session_id = verify_token(token, tenant.id, settings.secret_key)
    except TokenError as e:
        raise ChatError(e.message, 401) from e
    session = db.scalar(
        select(ChatSession).where(ChatSession.id == session_id, ChatSession.tenant_id == tenant.id)
    )
    if session is None:
        raise ChatError("Session not found. Please start a new chat.", 401)
    return session


def require_session(
    db: Session, tenant: Tenant, token: str | None, settings: Settings
) -> ChatSession:
    if not token:
        raise ChatError("Missing session token", 401)
    return resolve_session(db, tenant, token, settings)


def user_message_count(db: Session, session: ChatSession) -> int:
    return db.scalar(
        select(func.count(ChatMessage.id)).where(
            ChatMessage.session_id == session.id,
            ChatMessage.tenant_id == session.tenant_id,
            ChatMessage.role == MessageRole.user.value,
        )
    )


def check_session_limit(db: Session, session: ChatSession, settings: Settings) -> None:
    if user_message_count(db, session) >= settings.max_user_messages_per_session:
        raise ChatError("This conversation is too long. Please start a new chat.", 429)


def load_history(db: Session, session: ChatSession, turns: int) -> list[dict[str, str]]:
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session.id, ChatMessage.tenant_id == session.tenant_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(turns * 2)
    ).all()
    return [{"role": m.role, "content": m.content} for m in reversed(rows)]


def save_turn(
    db: Session, tenant: Tenant, session: ChatSession, question: str, answer: Answer
) -> None:
    # Timestamps are set explicitly (not by the database) so the two messages of one turn keep a
    # stable order: Postgres' now() returns the same value for everything in one transaction.
    now = datetime.now(UTC)
    db.add(
        ChatMessage(
            tenant_id=tenant.id,
            session_id=session.id,
            role=MessageRole.user.value,
            content=question,
            created_at=now,
        )
    )
    db.add(
        ChatMessage(
            tenant_id=tenant.id,
            session_id=session.id,
            role=MessageRole.assistant.value,
            content=answer.text,
            sources=[
                {
                    "n": c.n,
                    "source": c.source_name,
                    "section": c.heading,
                    "page": c.page,
                    "url": c.url,
                }
                for c in answer.citations
            ],
            confidence=round(answer.top_score, 3),
            created_at=now + timedelta(milliseconds=1),
        )
    )
    session.last_active_at = now
    if answer.escalate:
        meta = dict(session.meta or {})
        meta["escalations"] = [
            *meta.get("escalations", []),
            {"question": question[:300], "reason": answer.reason, "at": now.isoformat()},
        ][-20:]
        session.meta = meta
        session.escalated = True
    db.commit()


# ------------------------------------------------------------ answering
def handle_message(
    db: Session,
    llm: LLMProvider,
    settings: Settings,
    gate: GenerationGate,
    tenant: Tenant,
    session: ChatSession,
    text: str,
) -> Answer:
    check_session_limit(db, session, settings)
    history = load_history(db, session, settings.history_turns)
    question = answering.clean_question(text, settings.max_question_chars)
    lang = detect_language(question)
    answer = shortcut_answer(tenant, question, lang)  # no search, no model, no waiting for a slot
    try:
        if answer is None:
            with gate.slot():
                # An approved database tool answers fees, seats, dates and hostel exactly.
                # None means: use the documents, as before.
                answer = tool_answers.try_tool_answer(settings, llm, tenant, question, lang)
                if answer is None:
                    prepared = answering.prepare(db, llm, settings, tenant, text, history)
                    answer = answering.generate_answer(llm, settings, tenant, prepared, history)
    except Busy as e:
        raise ChatError(
            "The assistant is busy right now. Please try again in a moment.", 503
        ) from e
    except Exception as e:  # noqa: BLE001 - e.g. embedding service down
        log.exception("Chat failed")
        raise ChatError("The assistant is temporarily unavailable. Please try again.", 503) from e
    save_turn(db, tenant, session, question, answer)
    return answer


def shortcut_answer(tenant: Tenant, question: str, lang: str) -> Answer | None:
    """Questions that need no search and no model: "I want to talk to someone"."""
    if shortcuts.wants_human(question):
        return shortcuts.handoff_answer(tenant, lang)
    return None


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def answer_payload(a: Answer) -> dict:
    return {
        "answer": a.text,
        "citations": [
            {
                "n": c.n,
                "source": c.source_name,
                "section": c.heading,
                "page": c.page,
                "snippet": c.snippet,
                "url": c.url,
            }
            for c in a.citations
        ],
        "escalate": a.escalate,
        "reason": a.reason,
    }


def stream_message(
    session_factory: Callable[[], Session],
    llm: LLMProvider,
    settings: Settings,
    gate: GenerationGate,
    tenant_id: uuid.UUID,
    session_id: uuid.UUID,
    text: str,
    token: str,
) -> Iterator[str]:
    """Server-sent events: meta -> status* -> token* -> done (or error).

    Opens its own database session because the request-scoped one may already be closed by the
    time a streaming response is consumed.
    """
    yield sse("meta", {"session_token": token})
    try:
        with session_factory() as db:
            tenant = db.get(Tenant, tenant_id)
            session = db.get(ChatSession, session_id)
            if tenant is None or session is None:
                yield sse("error", {"message": "Session not found. Please start a new chat."})
                return
            try:
                check_session_limit(db, session, settings)
            except ChatError as e:
                yield sse("error", {"message": e.message})
                return
            history = load_history(db, session, settings.history_turns)
            question = answering.clean_question(text, settings.max_question_chars)
            lang = detect_language(question)
            final = shortcut_answer(tenant, question, lang)
            if final is not None:  # "talk to someone": fixed text, then the Talk to a person button
                yield sse("token", {"text": final.text})
            else:
                yield sse("status", {"text": STATUS_SEARCHING})
                with gate.slot():
                    final = tool_answers.try_tool_answer(settings, llm, tenant, question, lang)
                    if final is not None:  # exact answer from the admission database
                        yield sse("token", {"text": final.text})
                    else:
                        prepared = answering.prepare(db, llm, settings, tenant, text, history)
                        if not prepared.refuse:
                            yield sse("status", {"text": STATUS_WRITING})
                        for kind, payload in answering.stream_answer(
                            llm, settings, tenant, prepared, history
                        ):
                            if kind == "token":
                                yield sse("token", {"text": payload})
                            else:
                                final = payload
            if final is not None:
                save_turn(db, tenant, session, question, final)
                yield sse("done", answer_payload(final))
    except Busy:
        yield sse("error", {"message": "The assistant is busy right now. Please try again."})
    except Exception:  # noqa: BLE001
        log.exception("Streaming chat failed")
        yield sse(
            "error", {"message": "The assistant is temporarily unavailable. Please try again."}
        )


# ------------------------------------------------------------ escalation
def request_human(
    db: Session, session: ChatSession, name: str | None, contact: str, note: str | None
) -> None:
    contact = contact.strip()
    if not (_EMAIL.match(contact) or _PHONE.match(contact)):
        raise ChatError("Please enter a valid email address or phone number.", 422)
    meta = dict(session.meta or {})
    meta["handoff"] = {
        "name": (name or "").strip()[:100] or None,
        "contact": contact[:120],
        "note": (note or "").strip()[:500] or None,
        "requested_at": datetime.now(UTC).isoformat(),
    }
    session.meta = meta
    session.escalated = True
    db.commit()
