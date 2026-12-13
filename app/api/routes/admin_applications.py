"""Staff side of the application form (dashboard).

  staff        read submissions, set a review status, write a note
  admin/owner  design the form, delete a submission, export a CSV

Drafts are never shown to staff: an unfinished form is the applicant's, not the institution's.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import Principal, require_role
from app.core.config import Settings, get_settings
from app.db.models import STAFF_STATUSES, Application, ApplicationStatus
from app.db.session import get_db
from app.services import applications as svc

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/admin/{tenant_slug}/applications",
    tags=["admin: applications"],
    dependencies=[Depends(require_role("staff"))],
)


# ---------------------------------------------------------------- the form (design)
class FormIn(BaseModel):
    is_enabled: bool
    title: str = Field(min_length=1, max_length=120)
    intro: str = Field(default="", max_length=600)
    consent_text: str = Field(min_length=20, max_length=1500)
    retention_days: int = Field(ge=svc.MIN_RETENTION_DAYS, le=svc.MAX_RETENTION_DAYS)
    definition: svc.FormDefinition

    @field_validator("title", "intro", "consent_text")
    @classmethod
    def strip(cls, v: str) -> str:
        return v.strip()


@router.get("/form")
def get_form(
    principal: Principal = Depends(require_role("staff")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    return svc.form_payload(svc.get_form(db, principal.tenant), principal.tenant, settings)


@router.put("/form")
def put_form(
    body: FormIn,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    form = svc.save_form(
        db,
        principal.tenant,
        is_enabled=body.is_enabled,
        title=body.title,
        intro=body.intro,
        consent_text=body.consent_text,
        retention_days=body.retention_days,
        definition=body.definition,
    )
    log.info("application form saved (version %d)", form.version)
    return svc.form_payload(form, principal.tenant, settings)


@router.delete("/form", status_code=204)
def reset_form(
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> None:
    """Throw the designed form away so the starter form for this kind of institution comes back.
    Submitted applications are not touched: they keep the questions the applicant saw."""
    form = svc.get_form(db, principal.tenant)
    if form is not None:
        db.delete(form)
        db.commit()
        log.info("application form reset to the starter form")


# ---------------------------------------------------------------- submissions
def _load(db: Session, principal: Principal, application_id: uuid.UUID) -> Application:
    application = db.scalar(
        select(Application).where(
            Application.id == application_id,
            Application.tenant_id == principal.tenant.id,
            Application.status != ApplicationStatus.draft.value,
        )
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application


@router.get("")
def list_applications(
    status: str | None = Query(default=None, max_length=20),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_role("staff")),
    db: Session = Depends(get_db),
) -> dict:
    if status and status not in STAFF_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown status")
    rows, total = svc.list_submitted(db, principal.tenant, status, q, limit, offset)
    counts = svc.status_counts(db, principal.tenant)
    return {
        "items": [svc.summary_row(a) for a in rows],
        "total": total,
        "counts": {k: v for k, v in counts.items() if k != ApplicationStatus.draft.value},
        "open_drafts": counts[ApplicationStatus.draft.value],
    }


@router.get("/export.csv")
def export_csv(
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    rows = list(
        db.scalars(
            select(Application)
            .where(
                Application.tenant_id == principal.tenant.id,
                Application.status != ApplicationStatus.draft.value,
            )
            .order_by(Application.submitted_at.desc())
            .limit(settings.max_applications_export)
        )
    )
    # Count and who only: exports contain personal data, the log must not.
    log.info(
        "applications exported: %d row(s) by %s",
        len(rows),
        principal.user.id if principal.user else "dev-key",
    )
    filename = f"applications-{principal.tenant.slug}.csv"  # slug is a-z, 0-9 and dashes only
    return Response(
        svc.export_csv(rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{application_id}")
def get_application(
    application_id: uuid.UUID,
    principal: Principal = Depends(require_role("staff")),
    db: Session = Depends(get_db),
) -> dict:
    a = _load(db, principal, application_id)
    snap = a.form_snapshot or {}
    definition = svc.snapshot_definition(a)
    return {
        **svc.summary_row(a),
        "steps": svc.answers_view(a),
        "documents": svc.documents_view(definition, a.answers, a.checklist) if definition else [],
        "staff_note": a.staff_note,
        "consent_at": svc.as_utc(a.consent_at),
        "consent_version": a.consent_version,
        "consent_text": snap.get("consent_text"),
    }


class ReviewIn(BaseModel):
    status: str | None = None
    staff_note: str | None = Field(default=None, max_length=1000)

    @field_validator("status")
    @classmethod
    def known_status(cls, v: str | None) -> str | None:
        if v is not None and v not in STAFF_STATUSES:
            raise ValueError("Unknown status")
        return v


@router.patch("/{application_id}")
def review_application(
    application_id: uuid.UUID,
    body: ReviewIn,
    principal: Principal = Depends(require_role("staff")),
    db: Session = Depends(get_db),
) -> dict:
    a = _load(db, principal, application_id)
    if body.status is not None:
        a.status = body.status
    if "staff_note" in body.model_fields_set:
        a.staff_note = (body.staff_note or "").strip() or None
    db.commit()
    return svc.summary_row(a) | {"staff_note": a.staff_note}


@router.delete("/{application_id}", status_code=204)
def delete_application(
    application_id: uuid.UUID,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> None:
    a = _load(db, principal, application_id)
    ref = a.ref
    svc.delete_application(db, a)
    log.info("application %s deleted by staff", ref)
