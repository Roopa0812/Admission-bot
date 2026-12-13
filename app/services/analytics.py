"""Numbers for the staff Analytics page (Phase 10).

Everything is computed from chats that are still stored, for ONE tenant. A turn is a user
question plus the assistant message that followed it. Nothing here calls a model.

  topic   : keyword rules on the question (app/services/topics.py), a guide, not exact
  source  : "database" when the answer cites the admission database, "not_answered" when it
            cites nothing (the bot declined or handed over to a person), else "documents"
  reason  : why a question was not answered, read from the session's escalation log
"""

from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ChatMessage, ChatSession, MessageRole, Tenant
from app.services.tool_answers import SOURCE_NAME as DATABASE_SOURCE
from app.services.topics import LABELS, TOPICS, topic_of

MAX_MESSAGES = 40_000  # safety cap; the result says when it was hit
UNKNOWN_REASON = "unknown"
_MATCH_WINDOW = timedelta(seconds=5)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def source_kind(sources: list | None) -> str:
    """'database', 'documents' or 'not_answered', from the citations saved with an answer."""
    if not sources:
        return "not_answered"
    if any(isinstance(s, dict) and s.get("source") == DATABASE_SOURCE for s in sources):
        return "database"
    return "documents"


def _reason_for(asked_at: datetime, escalations: list) -> str:
    """The escalation logged at the moment this question was asked (same instant, +-5 s)."""
    best: tuple[timedelta, str] | None = None
    for e in escalations:
        try:
            at = _utc(datetime.fromisoformat(e["at"]))
        except (KeyError, TypeError, ValueError):
            continue
        gap = abs(at - asked_at)
        if gap <= _MATCH_WINDOW and (best is None or gap < best[0]):
            best = (gap, str(e.get("reason") or UNKNOWN_REASON))
    return best[1] if best else UNKNOWN_REASON


def build_report(db: Session, tenant: Tenant, days: int, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    rows = db.execute(
        select(ChatMessage, ChatSession.meta)
        .join(ChatSession, ChatSession.id == ChatMessage.session_id)
        .where(
            ChatMessage.tenant_id == tenant.id,
            ChatSession.tenant_id == tenant.id,
            ChatMessage.created_at >= since,
        )
        .order_by(ChatMessage.session_id, ChatMessage.created_at)
        .limit(MAX_MESSAGES)
    ).all()

    topics: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    total = 0
    pending: tuple[ChatMessage, list] | None = None  # the user message waiting for its answer
    for message, meta in rows:
        if message.role == MessageRole.user.value:
            pending = (message, (meta or {}).get("escalations", []))
        elif message.role == MessageRole.assistant.value and pending is not None:
            question, escalations = pending
            pending = None
            if question.session_id != message.session_id:
                continue
            total += 1
            topics[topic_of(question.content)] += 1
            kind = source_kind(message.sources)
            sources[kind] += 1
            if kind == "not_answered":
                reasons[_reason_for(_utc(question.created_at), escalations)] += 1

    return {
        "days": days,
        "since": since.isoformat(),
        "total_questions": total,
        "by_topic": [
            {"topic": key, "label": label, "count": topics.get(key, 0)} for key, label in TOPICS
        ],
        "by_source": {
            "database": sources.get("database", 0),
            "documents": sources.get("documents", 0),
            "not_answered": sources.get("not_answered", 0),
        },
        "unanswered_by_reason": [
            {"reason": reason, "count": count} for reason, count in reasons.most_common()
        ],
        "truncated": len(rows) >= MAX_MESSAGES,
        "topics_are_estimates": True,
    }


__all__ = ["LABELS", "build_report", "source_kind"]
