"""Public application endpoints (no login): consent, guided form, draft, submit, delete my data.

An applicant is identified by a signed application token (header X-Application-Token) that is
created only after they accept the consent text. The token is tied to one institution and one
application, expires with the draft, and stops working the moment the data is deleted.

Personal data never goes into logs: handlers log nothing about answers, and error messages never
repeat a submitted value.
"""

import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes.public_chat import client_ip, public_tenant
from app.core.config import Settings, get_settings
from app.core.ratelimit import RateLimiter
from app.core.tokens import TokenError, issue_application_token, verify_application_token
from app.db.models import Application, ApplicationStatus, Tenant
from app.db.session import get_db
from app.services import applications as svc

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/public/{site_key}/apply", tags=["public application form (no login)"]
)


class ApplyLimiters:
    def __init__(self, settings: Settings):
        self.new_drafts = RateLimiter(settings.application_new_drafts_per_hour_per_ip, 3600.0)
        self.writes = RateLimiter(settings.application_writes_per_minute, 60.0)


def get_apply_limiters(
    request: Request, settings: Settings = Depends(get_settings)
) -> ApplyLimiters:
    if not hasattr(request.app.state, "apply_limiters"):
        request.app.state.apply_limiters = ApplyLimiters(settings)
    return request.app.state.apply_limiters


def _fail(e: svc.ApplicationError) -> None:
    detail: str | dict = e.message
    if e.errors:
        detail = {"message": e.message, "errors": e.errors}
    raise HTTPException(status_code=e.status_code, detail=detail) from e


def _too_many(retry: int | None) -> None:
    if retry is not None:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait a moment.",
            headers={"Retry-After": str(retry)},
        )


def current_application(
    tenant: Tenant,
    token: str | None,
    db: Session,
    settings: Settings,
    limiters: ApplyLimiters | None = None,
) -> Application:
    """The application the token points to, or 401 (invalid, expired, deleted)."""
    if not token:
        raise HTTPException(status_code=401, detail="Missing application link")
    try:
        application_id = verify_application_token(token, tenant.id, settings.secret_key)
    except TokenError as e:
        raise HTTPException(status_code=401, detail=e.message) from e
    application = db.scalar(
        select(Application).where(
            Application.id == application_id, Application.tenant_id == tenant.id
        )
    )
    expired = application is not None and svc.as_utc(application.expires_at) <= svc.utcnow()
    if application is None or expired:  # expired data is unreachable even before the purge runs
        raise HTTPException(
            status_code=401, detail="This application was deleted or has expired."
        )
    if limiters is not None:
        _too_many(limiters.writes.hit(str(application.id)))
    return application


def _check_size(answers: dict) -> None:
    if len(answers) > 80 or any(
        isinstance(v, str) and len(v) > svc.MAX_ANSWER_CHARS for v in answers.values()
    ):
        raise HTTPException(status_code=422, detail="The answers are too large.")


class AnswersIn(BaseModel):
    answers: dict[str, str | bool | None] = Field(default_factory=dict)
    checklist: dict[str, bool] = Field(default_factory=dict)


class OptionalAnswersIn(BaseModel):
    answers: dict[str, str | bool | None] | None = None
    checklist: dict[str, bool] | None = None


class StartIn(BaseModel):
    consent: bool
    consent_version: int


@router.get("/form")
def get_form(
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    form = svc.get_form(db, tenant)
    if form is None or not form.is_enabled:
        raise HTTPException(status_code=404, detail="Applications are not open right now.")
    return svc.public_form_payload(form, settings)


@router.post("/start", status_code=201)
def start(
    body: StartIn,
    request: Request,
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limiters: ApplyLimiters = Depends(get_apply_limiters),
) -> dict:
    """Accepting the consent text creates the draft. Nothing is stored before this."""
    if not body.consent:
        raise HTTPException(
            status_code=422, detail="You need to accept the consent text to start an application."
        )
    _too_many(limiters.new_drafts.hit(f"{tenant.id}:{client_ip(request, settings)}"))
    try:
        application = svc.start_application(
            db, tenant, svc.get_form(db, tenant), body.consent_version, settings
        )
    except svc.ApplicationError as e:
        _fail(e)
    ttl = settings.application_draft_days * 86400
    return {
        "token": issue_application_token(application.id, tenant.id, settings.secret_key, ttl),
        "ref": application.ref,
        "expires_at": svc.as_utc(application.expires_at),
    }


@router.get("/application")
def get_application(
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    x_application_token: str | None = Header(default=None),
) -> dict:
    application = current_application(tenant, x_application_token, db, settings)
    form = svc.get_form(db, tenant)
    base = {
        "ref": application.ref,
        "status": application.status,
        "expires_at": svc.as_utc(application.expires_at),
    }
    if application.status != ApplicationStatus.draft.value:
        definition = svc.snapshot_definition(application)
        docs = (
            svc.documents_view(definition, application.answers, application.checklist)
            if definition
            else []
        )
        return {**base, "submitted": True, "documents": docs}
    if form is None or not form.is_enabled:
        raise HTTPException(status_code=409, detail="Applications are closed right now.")
    return {
        **base,
        "submitted": False,
        "answers": application.answers,
        "checklist": application.checklist,
        "form_changed": application.form_version != form.version,
        "form": svc.public_form_payload(form, settings),
    }


@router.put("/application")
def save_application(
    body: AnswersIn,
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limiters: ApplyLimiters = Depends(get_apply_limiters),
    x_application_token: str | None = Header(default=None),
) -> dict:
    """Save the whole current state of the draft (the page always sends everything it has)."""
    _check_size(body.answers)
    application = current_application(tenant, x_application_token, db, settings, limiters)
    try:
        svc.save_draft(
            db, application, svc.get_form(db, tenant), body.answers, body.checklist, settings
        )
    except svc.ApplicationError as e:
        _fail(e)
    return {"saved": True, "expires_at": svc.as_utc(application.expires_at)}


@router.post("/application/submit")
def submit_application(
    body: OptionalAnswersIn,
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    limiters: ApplyLimiters = Depends(get_apply_limiters),
    x_application_token: str | None = Header(default=None),
) -> dict:
    if body.answers is not None:
        _check_size(body.answers)
    application = current_application(tenant, x_application_token, db, settings, limiters)
    try:
        result = svc.submit_application(
            db, application, svc.get_form(db, tenant), body.answers, body.checklist, settings
        )
    except svc.ApplicationError as e:
        _fail(e)
    return {
        **result,
        "message": (
            f"Thank you! Your application reference is {result['ref']}. "
            "The admissions team will contact you."
        ),
    }


@router.delete("/application", status_code=204)
def delete_my_data(
    tenant: Tenant = Depends(public_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    x_application_token: str | None = Header(default=None),
) -> None:
    """The applicant erases their own draft or submission (works after submitting too)."""
    application = current_application(tenant, x_application_token, db, settings)
    svc.delete_application(db, application)
