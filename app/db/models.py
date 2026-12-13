"""Phase 1 data model.

Multi-tenancy rule: every table except `tenants` carries a `tenant_id`, and every
query in the application must filter by it (see app/db/tenancy.py).

Only portable column types are used (Uuid, JSON, String) so the same models work
on Postgres in production and SQLite in unit tests. Enum-like fields are plain
strings validated in Python, which keeps migrations simple.
"""

import enum
import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class InstitutionType(enum.StrEnum):
    college = "college"
    school = "school"
    hospital = "hospital"


class Role(enum.StrEnum):
    owner = "owner"
    admin = "admin"
    staff = "staff"


class SourceType(enum.StrEnum):
    document = "document"
    website = "website"
    database = "database"


class SourceStatus(enum.StrEnum):
    pending = "pending"
    processing = "processing"
    ready = "ready"
    failed = "failed"


class MessageRole(enum.StrEnum):
    user = "user"
    assistant = "assistant"
    system = "system"


EMBED_DIM = 1024  # must match EMBED_MODEL (bge-m3). Changing it needs a migration + re-embedding.


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    institution_type: Mapped[str] = mapped_column(String(20), default=InstitutionType.college.value)
    # Public key used by the anonymous chat widget to identify the tenant.
    site_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # Origins allowed to embed the widget, e.g. ["https://www.example.edu"].
    allowed_domains: Mapped[list] = mapped_column(JSON, default=list)
    # bot_name, welcome_message, languages, theme, escalation_email ...
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    plan: Mapped[str] = mapped_column(String(20), default="free")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    users: Mapped[list["User"]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )


class User(Base):
    """Institution staff who sign in to the dashboard. Visitors never need an account."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20), default=Role.staff.value)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    tenant: Mapped[Tenant] = relationship(back_populates="users")


class KnowledgeSource(Base):
    """One document upload, website crawl, or database connection feeding the knowledge base."""

    __tablename__ = "knowledge_sources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    type: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(300))
    # document: {"path": ...}; website: {"url": ..., "max_pages": ...}; database: {...}
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default=SourceStatus.pending.value)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatSession(Base):
    """An anonymous conversation. Identified by a random session token, no login."""

    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    language: Mapped[str] = mapped_column(String(10), default="en")
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="ChatMessage.created_at"
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    # Citations: [{"source": "fees.pdf", "page": 2, "snippet": "..."}]
    sources: Mapped[list] = mapped_column(JSON, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    session: Mapped[ChatSession] = relationship(back_populates="messages")


class Chunk(Base):
    """A searchable piece of a knowledge source, with its embedding.

    On Postgres `embedding` is a pgvector column; on SQLite (unit tests) it falls back to JSON.
    """

    __tablename__ = "chunks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # {"heading": "Fee Structure > B.Tech"} and anything else useful for citations
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBED_DIM).with_variant(JSON(), "sqlite"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ).ddl_if(dialect="postgresql"),
    )


class ApplicationStatus(enum.StrEnum):
    draft = "draft"  # started, not submitted: deleted after APPLICATION_DRAFT_DAYS idle
    new = "new"  # submitted, nobody has looked yet
    in_review = "in_review"
    needs_info = "needs_info"
    done = "done"


STAFF_STATUSES = (
    ApplicationStatus.new.value,
    ApplicationStatus.in_review.value,
    ApplicationStatus.needs_info.value,
    ApplicationStatus.done.value,
)


class ApplicationForm(Base):
    """The application form an institution's staff designed (one per institution)."""

    __tablename__ = "application_forms"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id"), unique=True, index=True
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    title: Mapped[str] = mapped_column(String(120))
    intro: Mapped[str] = mapped_column(Text, default="")
    consent_text: Mapped[str] = mapped_column(Text)
    consent_version: Mapped[int] = mapped_column(Integer, default=1)
    retention_days: Mapped[int] = mapped_column(Integer, default=90)
    # {"steps": [{title, description, fields: [...]}], "checklist": [...]}; validated on save
    definition: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)  # +1 whenever the definition changes
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Application(Base):
    """One applicant's draft or submission. Holds personal data: it is deleted automatically
    (expires_at) and never written to logs. Cleared by purge_expired() in services/applications."""

    __tablename__ = "applications"
    __table_args__ = (
        Index("ix_applications_tenant_ref", "tenant_id", "ref", unique=True),
        Index("ix_applications_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    ref: Mapped[str] = mapped_column(String(16))  # short code the applicant can quote to staff
    status: Mapped[str] = mapped_column(String(20), default=ApplicationStatus.draft.value)
    answers: Mapped[dict] = mapped_column(JSON, default=dict)  # field key -> str | bool
    # checklist key -> bool, ticked by the applicant (self-declared, nothing is uploaded)
    checklist: Mapped[dict] = mapped_column(JSON, default=dict)
    form_version: Mapped[int] = mapped_column(Integer, default=1)
    # The consent the applicant accepted (set at start) plus, once submitted, the form as they saw
    # it (labels, fields), so editing the form later never makes an old submission unreadable.
    form_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    consent_version: Mapped[int] = mapped_column(Integer, default=1)
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    staff_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


# ---------------------------------------------------------------------------------------------
# Phase 6, step 3: the institution's admission facts that the bot may look up with an approved,
# read-only tool (see app/tools/catalog.py). One small table per tool. Values in `programme`,
# `quota`, `event` and `room_type` come from the closed lists of the tool catalog.
# Row-level security (Postgres only, migration 0004) lets the read-only role see one tenant's
# rows at a time.
# ---------------------------------------------------------------------------------------------


class TuitionFee(Base):
    """Yearly tuition of a programme for one admission quota (tool: get_tuition_fee)."""

    __tablename__ = "tuition_fees"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "programme", "quota", name="uq_tuition_fees_tenant_prog_quota"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    programme: Mapped[str] = mapped_column(String(40))
    quota: Mapped[str] = mapped_column(String(20))  # merit | management | nri | all
    amount: Mapped[int] = mapped_column(Integer)  # whole currency units per year
    currency: Mapped[str] = mapped_column(String(3))  # INR, USD ...


class ProgrammeSeats(Base):
    """Sanctioned intake of a programme (tool: get_seat_count)."""

    __tablename__ = "programme_seats"
    __table_args__ = (
        UniqueConstraint("tenant_id", "programme", name="uq_programme_seats_tenant_prog"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    programme: Mapped[str] = mapped_column(String(40))
    seats: Mapped[int] = mapped_column(Integer)


class AdmissionDate(Base):
    """A date, or a date range, in the admission calendar (tool: get_important_date)."""

    __tablename__ = "admission_dates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "event", name="uq_admission_dates_tenant_event"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    event: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(120))  # how the calendar names it
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)  # set for ranges


class HostelFee(Base):
    """Yearly hostel fee of a room type (tool: get_hostel_fee)."""

    __tablename__ = "hostel_fees"
    __table_args__ = (
        UniqueConstraint("tenant_id", "room_type", name="uq_hostel_fees_tenant_room"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id"))
    room_type: Mapped[str] = mapped_column(String(30))
    amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    includes: Mapped[str] = mapped_column(String(200), default="")  # e.g. "mess, Wi-Fi, laundry"
