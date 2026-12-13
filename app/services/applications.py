"""Guided application forms (Phase 7).

Privacy rules this module enforces (see docs/APPLICATIONS.md):
  * nothing is stored before the applicant accepts the consent text (the draft is created by it);
  * drafts and submissions have an expiry date and are deleted by purge_expired();
  * answers are never logged: log lines only carry counts and random reference codes;
  * the checklist is a list of documents to bring; no files are uploaded or stored.

The language model is deliberately not involved: fields are collected by a fixed form, so personal
data never reaches a prompt, the chat history or the model server.
"""

import csv
import io
import logging
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import (
    Application,
    ApplicationForm,
    ApplicationStatus,
    InstitutionType,
    Tenant,
)
from app.services.accounts import EMAIL_RE

log = logging.getLogger(__name__)

KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 \-]{6,18}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NUMERIC_CELL_RE = re.compile(r"^[+-]?[0-9][0-9 ()\-.]*$")
REF_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L: easy to read out on the phone

FieldType = Literal["text", "textarea", "email", "phone", "number", "date", "select", "checkbox"]
USE_AS_TYPE = {"name": "text", "email": "email", "phone": "phone"}
MAX_ANSWER_CHARS = 5000  # hard cap for any single submitted value, before field rules apply
MAX_FIELDS = 40
MIN_RETENTION_DAYS, MAX_RETENTION_DAYS = 30, 365


class ApplicationError(Exception):
    def __init__(self, message: str, status_code: int = 400, errors: dict | None = None):
        super().__init__(message)
        self.message, self.status_code, self.errors = message, status_code, errors or {}


# ------------------------------------------------------------------ form definition (staff input)
class ShowIf(BaseModel):
    """Show an item only when an earlier select/checkbox field has this value."""

    model_config = ConfigDict(extra="forbid")
    field: str = Field(max_length=40)
    equals: str = Field(max_length=80)


class FieldDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    label: str = Field(min_length=1, max_length=120)
    type: FieldType
    required: bool = False
    help: str = Field(default="", max_length=200)
    options: list[str] = Field(default_factory=list)
    max_length: int | None = Field(default=None, ge=1, le=2000)
    min_value: float | None = None
    max_value: float | None = None
    use_as: Literal["name", "email", "phone"] | None = None
    show_if: ShowIf | None = None

    @field_validator("key")
    @classmethod
    def key_shape(cls, v: str) -> str:
        if not KEY_RE.match(v):
            raise ValueError(
                "Field keys start with a lowercase letter and use only a-z, 0-9 and _ (max 40)."
            )
        return v

    @field_validator("label", "help")
    @classmethod
    def strip_text(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def consistent(self) -> "FieldDef":
        if not self.label:
            raise ValueError("Every field needs a label.")
        if self.type == "select":
            opts = [o.strip() for o in self.options]
            if not 2 <= len(opts) <= 30:
                raise ValueError(f"'{self.label}': a choice field needs 2 to 30 options.")
            if any(not o or len(o) > 80 for o in opts):
                raise ValueError(f"'{self.label}': options must be 1 to 80 characters.")
            if len({o.lower() for o in opts}) != len(opts):
                raise ValueError(f"'{self.label}': options must be different from each other.")
            self.options = opts
        elif self.options:
            raise ValueError(f"'{self.label}': only choice fields have options.")
        if self.max_length is not None and self.type not in ("text", "textarea"):
            raise ValueError(f"'{self.label}': a length limit only applies to text fields.")
        if (self.min_value is not None or self.max_value is not None) and self.type != "number":
            raise ValueError(f"'{self.label}': min/max only apply to number fields.")
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(f"'{self.label}': minimum is larger than maximum.")
        if self.use_as and USE_AS_TYPE[self.use_as] != self.type:
            raise ValueError(
                f"'{self.label}': a field used as the applicant's {self.use_as} must be of type "
                f"{USE_AS_TYPE[self.use_as]}."
            )
        return self


class StepDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    fields: list[FieldDef] = Field(min_length=1, max_length=15)


class ChecklistItem(BaseModel):
    """A document to keep ready. `required` is a label for the applicant and staff: it never blocks
    submitting, because people often apply before they hold every document."""

    model_config = ConfigDict(extra="forbid")
    key: str
    label: str = Field(min_length=1, max_length=150)
    help: str = Field(default="", max_length=200)
    required: bool = True
    show_if: ShowIf | None = None

    @field_validator("key")
    @classmethod
    def key_shape(cls, v: str) -> str:
        if not KEY_RE.match(v):
            raise ValueError("Checklist keys use only a-z, 0-9 and _ and start with a letter.")
        return v

    @field_validator("label", "help")
    @classmethod
    def strip_text(cls, v: str) -> str:
        return v.strip()


class FormDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[StepDef] = Field(min_length=1, max_length=8)
    checklist: list[ChecklistItem] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def cross_checks(self) -> "FormDefinition":
        flat = [f for s in self.steps for f in s.fields]
        if len(flat) > MAX_FIELDS:
            raise ValueError(f"A form can have at most {MAX_FIELDS} fields in total.")
        keys = [f.key for f in flat]
        if len(set(keys)) != len(keys):
            raise ValueError("Every field needs its own key; two fields share one.")
        ck = [c.key for c in self.checklist]
        if len(set(ck)) != len(ck):
            raise ValueError("Every checklist item needs its own key; two items share one.")
        for use in USE_AS_TYPE:
            if sum(1 for f in flat if f.use_as == use) > 1:
                raise ValueError(f"Only one field can be used as the applicant's {use}.")

        position = {f.key: i for i, f in enumerate(flat)}
        by_key = {f.key: f for f in flat}

        def check(owner: str, show_if: ShowIf | None, before: int | None) -> None:
            if show_if is None:
                return
            target = by_key.get(show_if.field)
            if target is None:
                raise ValueError(f"'{owner}' depends on a field that does not exist.")
            if before is not None and position[target.key] >= before:
                raise ValueError(f"'{owner}' can only depend on a field that comes before it.")
            if target.type == "select":
                if show_if.equals not in target.options:
                    raise ValueError(
                        f"'{owner}': '{show_if.equals}' is not an option of its field."
                    )
            elif target.type == "checkbox":
                if show_if.equals not in ("true", "false"):
                    raise ValueError(f"'{owner}': a checkbox condition must be true or false.")
            else:
                raise ValueError(f"'{owner}' can only depend on a choice or checkbox field.")

        for i, f in enumerate(flat):
            check(f.label, f.show_if, i)
        for c in self.checklist:
            check(c.label, c.show_if, None)
        return self

    def fields(self) -> list[FieldDef]:
        return [f for s in self.steps for f in s.fields]


# ------------------------------------------------------------------ starter forms
def _f(key, label, type_, **kw) -> dict:
    return {"key": key, "label": label, "type": type_, **kw}


def _c(key, label, **kw) -> dict:
    return {"key": key, "label": label, **kw}


_BTECH, _LATERAL, _PG, _NRI = (
    "B.Tech (first year)",
    "Lateral entry (second year)",
    "M.Tech / MBA",
    "NRI / foreign national",
)

STARTERS: dict[str, dict] = {
    InstitutionType.college.value: {
        "steps": [
            {
                "title": "About you",
                "fields": [
                    _f("full_name", "Full name", "text", required=True, use_as="name"),
                    _f("email", "Email address", "email", required=True, use_as="email"),
                    _f("phone", "Mobile number", "phone", required=True, use_as="phone"),
                    _f("date_of_birth", "Date of birth", "date"),
                ],
            },
            {
                "title": "Your programme",
                "fields": [
                    _f("programme", "Programme", "select", required=True,
                       options=[_BTECH, _LATERAL, _PG, _NRI]),
                    _f("course", "Preferred branch or course", "text", max_length=120),
                    _f("last_percentage", "Percentage in your last qualification", "number",
                       min_value=0, max_value=100, help="Use the percentage, not the grade."),
                ],
            },
            {
                "title": "Declaration",
                "fields": [
                    _f("declaration", "I confirm that the information I gave is correct.",
                       "checkbox", required=True),
                ],
            },
        ],
        "checklist": [
            _c("marksheet_10", "10th standard mark sheet"),
            _c("marksheet_12", "12th standard mark sheet",
               show_if={"field": "programme", "equals": _BTECH}),
            _c("entrance_score", "DCET or JEE Main score card, or counselling allotment order",
               show_if={"field": "programme", "equals": _BTECH}),
            _c("diploma_docs", "Diploma mark sheets of all semesters and completion certificate",
               show_if={"field": "programme", "equals": _LATERAL}),
            _c("degree_docs", "Degree certificate and consolidated mark sheets",
               show_if={"field": "programme", "equals": _PG}),
            _c("pg_score", "GATE / PGCET / CAT / MAT / TANCET score card",
               show_if={"field": "programme", "equals": _PG}),
            _c("passport_visa", "Passport and visa copies",
               show_if={"field": "programme", "equals": _NRI}),
            _c("transfer_certificate", "Transfer Certificate"),
            _c("id_proof", "Identity proof (Aadhaar card copy, or passport for NRI students)"),
            _c("photos", "Six recent passport-size photographs", required=False),
        ],
    },
    InstitutionType.school.value: {
        "steps": [
            {
                "title": "The student",
                "fields": [
                    _f("student_name", "Student's full name", "text", required=True,
                       use_as="name"),
                    _f("date_of_birth", "Date of birth", "date", required=True),
                    _f("grade", "Class applying for", "select", required=True,
                       options=["Nursery", "LKG", "UKG"] + [f"Grade {n}" for n in range(1, 13)]),
                ],
            },
            {
                "title": "Parent or guardian",
                "fields": [
                    _f("parent_name", "Parent or guardian name", "text", required=True),
                    _f("email", "Email address", "email", required=True, use_as="email"),
                    _f("phone", "Mobile number", "phone", required=True, use_as="phone"),
                ],
            },
        ],
        "checklist": [
            _c("birth_certificate", "Birth certificate"),
            _c("report_card", "Previous class report card", required=False),
            _c("address_proof", "Address proof"),
            _c("parent_id", "Parent or guardian ID proof"),
            _c("photos", "Recent passport-size photographs", required=False),
        ],
    },
    InstitutionType.hospital.value: {
        "steps": [
            {
                "title": "Patient details",
                "fields": [
                    _f("full_name", "Patient's full name", "text", required=True, use_as="name"),
                    _f("date_of_birth", "Date of birth", "date", required=True),
                    _f("phone", "Mobile number", "phone", required=True, use_as="phone"),
                    _f("email", "Email address", "email", use_as="email"),
                ],
            },
            {
                "title": "Your visit",
                "description": "Only share what the admissions desk needs. Do not write medical "
                "details here that you are not asked for.",
                "fields": [
                    _f("department", "Department", "select", required=True,
                       options=["General medicine", "Orthopaedics", "Paediatrics",
                                "Gynaecology", "Other / not sure"]),
                    _f("preferred_date", "Preferred date", "date"),
                    _f("reason", "Reason for the visit (short)", "textarea", max_length=500),
                ],
            },
        ],
        "checklist": [
            _c("photo_id", "Photo ID"),
            _c("referral_letter", "Referral letter from your doctor", required=False),
            _c("previous_reports", "Previous reports and prescriptions", required=False),
            _c("insurance_card", "Insurance card (if you have one)", required=False),
        ],
    },
}


def starter_definition(institution_type: str) -> dict:
    return STARTERS.get(institution_type) or STARTERS[InstitutionType.college.value]


def default_consent_text(tenant: Tenant) -> str:
    return (
        f"I agree that {tenant.name} may store the information I enter in this form, only to "
        "process my application and to contact me about it."
    )


def retention_notice(retention_days: int, draft_days: int) -> str:
    return (
        f"After you submit, your application is kept for {retention_days} days and then deleted "
        f"automatically. A draft you do not finish is deleted after {draft_days} days without "
        "changes. You can delete your data yourself at any time."
    )


# ------------------------------------------------------------------ form storage
def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; they were stored as UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def get_form(db: Session, tenant: Tenant) -> ApplicationForm | None:
    return db.scalar(select(ApplicationForm).where(ApplicationForm.tenant_id == tenant.id))


def form_payload(form: ApplicationForm | None, tenant: Tenant, settings: Settings) -> dict:
    """What staff see: the saved form, or the starter for this institution type (not yet saved)."""
    if form is None:
        return {
            "exists": False,
            "is_enabled": False,
            "title": f"Apply to {tenant.name}",
            "intro": "",
            "consent_text": default_consent_text(tenant),
            "consent_version": 1,
            "retention_days": settings.application_default_retention_days,
            "version": 0,
            "definition": FormDefinition.model_validate(
                starter_definition(tenant.institution_type)
            ).model_dump(mode="json"),
            "draft_days": settings.application_draft_days,
        }
    return {
        "exists": True,
        "is_enabled": form.is_enabled,
        "title": form.title,
        "intro": form.intro,
        "consent_text": form.consent_text,
        "consent_version": form.consent_version,
        "retention_days": form.retention_days,
        "version": form.version,
        "definition": form.definition,
        "draft_days": settings.application_draft_days,
    }


def public_form_payload(form: ApplicationForm, settings: Settings) -> dict:
    return {
        "title": form.title,
        "intro": form.intro,
        "consent_text": form.consent_text,
        "consent_version": form.consent_version,
        "retention_notice": retention_notice(form.retention_days, settings.application_draft_days),
        "version": form.version,
        "steps": form.definition["steps"],
        "checklist": form.definition.get("checklist", []),
    }


def save_form(
    db: Session,
    tenant: Tenant,
    *,
    is_enabled: bool,
    title: str,
    intro: str,
    consent_text: str,
    retention_days: int,
    definition: FormDefinition,
) -> ApplicationForm:
    new_def = definition.model_dump(mode="json")
    form = get_form(db, tenant)
    if form is None:
        form = ApplicationForm(
            tenant_id=tenant.id,
            is_enabled=is_enabled,
            title=title,
            intro=intro,
            consent_text=consent_text,
            consent_version=1,
            retention_days=retention_days,
            definition=new_def,
            version=1,
        )
        db.add(form)
    else:
        if form.definition != new_def:
            form.version += 1
        if form.consent_text != consent_text:
            form.consent_version += 1  # applicants must see (and accept) the new wording
        form.is_enabled, form.title, form.intro = is_enabled, title, intro
        form.consent_text, form.retention_days, form.definition = (
            consent_text,
            retention_days,
            new_def,
        )
    db.commit()
    return form


# ------------------------------------------------------------------ validating answers
def _clean_text(raw: str, *, multiline: bool) -> str | None:
    text = raw.strip()
    allowed = "\n\r\t" if multiline else ""
    if any(ord(c) < 32 and c not in allowed for c in text):
        raise ValueError("Please remove the special characters.")
    return text or None


def validate_value(field: FieldDef, raw) -> str | bool | None:
    """Normalised value, None when empty. Raises ValueError with a message that never repeats the
    value back (answers are personal data)."""
    if field.type == "checkbox":
        if raw is None or raw == "":
            return False
        if not isinstance(raw, bool):
            raise ValueError("Tick or untick the box.")
        return raw
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError("Please enter text.")
    if len(raw) > MAX_ANSWER_CHARS:
        raise ValueError("That answer is too long.")
    text = _clean_text(raw, multiline=field.type == "textarea")
    if text is None:
        return None
    if field.type in ("text", "textarea"):
        limit = field.max_length or (2000 if field.type == "textarea" else 200)
        if len(text) > limit:
            raise ValueError(f"Please keep this under {limit} characters.")
    elif field.type == "email":
        if len(text) > 254 or not EMAIL_RE.match(text):
            raise ValueError("Enter a valid email address.")
    elif field.type == "phone":
        if not PHONE_RE.match(text):
            raise ValueError("Enter a valid phone number (digits, spaces and dashes; + allowed).")
    elif field.type == "number":
        try:
            number = Decimal(text)
        except InvalidOperation:
            raise ValueError("Enter a number.") from None
        if not number.is_finite() or len(text) > 20:
            raise ValueError("Enter a number.")
        if field.min_value is not None and number < Decimal(str(field.min_value)):
            raise ValueError(f"The smallest allowed value is {field.min_value:g}.")
        if field.max_value is not None and number > Decimal(str(field.max_value)):
            raise ValueError(f"The largest allowed value is {field.max_value:g}.")
    elif field.type == "date":
        if not DATE_RE.match(text):
            raise ValueError("Enter a date as YYYY-MM-DD.")
        try:
            day = date.fromisoformat(text)
        except ValueError:
            raise ValueError("Enter a real calendar date.") from None
        if not date(1900, 1, 1) <= day <= date(2100, 12, 31):
            raise ValueError("Enter a date between 1900 and 2100.")
    elif field.type == "select":
        if text not in field.options:
            raise ValueError("Choose one of the listed options.")
    return text


def _shown(show_if: dict | ShowIf | None, answers: dict) -> bool:
    if show_if is None:
        return True
    cond = show_if if isinstance(show_if, dict) else show_if.model_dump()
    value = answers.get(cond["field"])
    if isinstance(value, bool):
        value = "true" if value else "false"
    return value == cond["equals"]


def process_answers(
    definition: FormDefinition, raw_answers: dict, *, final: bool
) -> tuple[dict, dict[str, str]]:
    """Validate and clean the answers. Unknown keys and answers to hidden fields are dropped (we
    keep only what the form asks for). `final` also enforces the required fields."""
    clean: dict[str, str | bool] = {}
    errors: dict[str, str] = {}
    for field in definition.fields():
        if not _shown(field.show_if, clean):
            continue
        try:
            value = validate_value(field, raw_answers.get(field.key))
        except ValueError as e:
            errors[field.key] = str(e)
            continue
        if field.type == "checkbox":
            if final and field.required and value is not True:
                errors[field.key] = "This must be ticked to continue."
            clean[field.key] = bool(value)
        elif value is None:
            if final and field.required:
                errors[field.key] = "This field is required."
        else:
            clean[field.key] = value
    return clean, errors


def visible_checklist(definition: FormDefinition, answers: dict) -> list[ChecklistItem]:
    return [c for c in definition.checklist if _shown(c.show_if, answers)]


def clean_checklist(definition: FormDefinition, raw: dict, answers: dict) -> dict[str, bool]:
    ticked = {k for k, v in (raw or {}).items() if v is True}
    return {c.key: c.key in ticked for c in visible_checklist(definition, answers)}


# ------------------------------------------------------------------ applicant lifecycle
def new_ref(db: Session, tenant: Tenant) -> str:
    for _ in range(8):
        ref = "APP-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(6))
        taken = db.scalar(
            select(Application.id).where(Application.tenant_id == tenant.id, Application.ref == ref)
        )
        if taken is None:
            return ref
    raise ApplicationError("Could not create a reference. Please try again.", 503)


def definition_of(form: ApplicationForm) -> FormDefinition:
    return FormDefinition.model_validate(form.definition)


def start_application(
    db: Session,
    tenant: Tenant,
    form: ApplicationForm | None,
    consent_version: int,
    settings: Settings,
) -> Application:
    if form is None or not form.is_enabled:
        raise ApplicationError("Applications are not open right now.", 404)
    if consent_version != form.consent_version:
        raise ApplicationError(
            "The consent text changed. Please read it again and accept it.", 409
        )
    open_drafts = db.scalar(
        select(func.count(Application.id)).where(
            Application.tenant_id == tenant.id,
            Application.status == ApplicationStatus.draft.value,
        )
    )
    if open_drafts >= settings.max_open_drafts_per_tenant:
        raise ApplicationError("Too many applications are open right now. Try again later.", 503)
    now = utcnow()
    application = Application(
        tenant_id=tenant.id,
        ref=new_ref(db, tenant),
        status=ApplicationStatus.draft.value,
        answers={},
        checklist={},
        form_version=form.version,
        # what the applicant accepted, kept exactly as shown to them
        form_snapshot={
            "consent_text": form.consent_text,
            "consent_version": form.consent_version,
            "retention_days": form.retention_days,
        },
        consent_version=form.consent_version,
        consent_at=now,
        expires_at=now + timedelta(days=settings.application_draft_days),
    )
    db.add(application)
    db.commit()
    return application


def _require_open_draft(application: Application, form: ApplicationForm | None) -> ApplicationForm:
    if application.status != ApplicationStatus.draft.value:
        raise ApplicationError("This application has already been submitted.", 409)
    if form is None or not form.is_enabled:
        raise ApplicationError("Applications are closed right now.", 409)
    return form


def save_draft(
    db: Session,
    application: Application,
    form: ApplicationForm | None,
    answers: dict,
    checklist: dict,
    settings: Settings,
) -> Application:
    form = _require_open_draft(application, form)
    definition = definition_of(form)
    clean, errors = process_answers(definition, answers, final=False)
    if errors:
        raise ApplicationError("Please fix the highlighted fields.", 422, errors)
    application.answers = clean
    application.checklist = clean_checklist(definition, checklist, clean)
    application.form_version = form.version
    application.expires_at = utcnow() + timedelta(days=settings.application_draft_days)
    db.commit()
    return application


def submit_application(
    db: Session,
    application: Application,
    form: ApplicationForm | None,
    answers: dict | None,
    checklist: dict | None,
    settings: Settings,
) -> dict:
    form = _require_open_draft(application, form)
    definition = definition_of(form)
    clean, errors = process_answers(
        definition, application.answers if answers is None else answers, final=True
    )
    if errors:
        raise ApplicationError("Please fix the highlighted fields.", 422, errors)
    ticked = clean_checklist(
        definition, application.checklist if checklist is None else checklist, clean
    )
    now = utcnow()
    promised = (application.form_snapshot or {}).get("retention_days", form.retention_days)
    keep_days = min(int(promised), form.retention_days)  # a shorter setting applies immediately
    snapshot = dict(application.form_snapshot or {})
    snapshot.update(
        {
            "form_version": form.version,
            "title": form.title,
            "definition": form.definition,
            "retention_days": keep_days,
        }
    )
    application.answers = clean
    application.checklist = ticked
    application.form_snapshot = snapshot
    application.form_version = form.version
    application.status = ApplicationStatus.new.value
    application.submitted_at = now
    application.expires_at = now + timedelta(days=keep_days)
    db.commit()
    return {
        "ref": application.ref,
        "retention_days": keep_days,
        "documents": documents_view(definition, clean, ticked, only_visible=True),
    }


def delete_application(db: Session, application: Application) -> None:
    db.delete(application)
    db.commit()


# ------------------------------------------------------------------ views
def documents_view(
    definition: FormDefinition, answers: dict, ticked: dict, *, only_visible: bool = True
) -> list[dict]:
    items = visible_checklist(definition, answers) if only_visible else definition.checklist
    return [
        {"key": c.key, "label": c.label, "help": c.help, "required": c.required,
         "have": bool(ticked.get(c.key))}
        for c in items
    ]


def snapshot_definition(application: Application) -> FormDefinition | None:
    snap = application.form_snapshot or {}
    if "definition" not in snap:
        return None  # a draft: staff never see drafts
    return FormDefinition.model_validate(snap["definition"])


def identity(application: Application) -> dict[str, str | None]:
    """Name / email / phone of the applicant, picked with the fields marked 'use as'."""
    out: dict[str, str | None] = {"name": None, "email": None, "phone": None}
    definition = snapshot_definition(application)
    if definition is None:
        return out
    for f in definition.fields():
        if f.use_as and isinstance(application.answers.get(f.key), str):
            out[f.use_as] = application.answers[f.key]
    return out


def answers_view(application: Application) -> list[dict]:
    """Answers grouped by step, using the labels the applicant saw."""
    definition = snapshot_definition(application)
    if definition is None:
        return []
    steps = []
    for step in definition.steps:
        rows = []
        for f in step.fields:
            if f.key not in application.answers:
                continue
            value = application.answers[f.key]
            rows.append({"key": f.key, "label": f.label, "type": f.type, "value": value})
        if rows:
            steps.append({"title": step.title, "fields": rows})
    return steps


def summary_row(application: Application) -> dict:
    who = identity(application)
    docs = (application.checklist or {}).values()
    return {
        "id": str(application.id),
        "ref": application.ref,
        "status": application.status,
        "name": who["name"],
        "email": who["email"],
        "phone": who["phone"],
        "submitted_at": as_utc(application.submitted_at),
        "expires_at": as_utc(application.expires_at),
        "documents_ready": sum(1 for v in docs if v),
        "documents_total": len(list(docs)),
    }


def list_submitted(
    db: Session, tenant: Tenant, status: str | None, q: str | None, limit: int, offset: int
) -> tuple[list[Application], int]:
    stmt = select(Application).where(
        Application.tenant_id == tenant.id,
        Application.status != ApplicationStatus.draft.value,
    )
    if status:
        stmt = stmt.where(Application.status == status)
    rows = list(db.scalars(stmt.order_by(Application.submitted_at.desc()).limit(2000)))
    if q and q.strip():
        needle = q.strip().lower()

        def hit(a: Application) -> bool:
            who = identity(a)
            hay = [a.ref, who["name"], who["email"], who["phone"]]
            return any(needle in h.lower() for h in hay if h)

        rows = [a for a in rows if hit(a)]
    return rows[offset : offset + limit], len(rows)


def status_counts(db: Session, tenant: Tenant) -> dict[str, int]:
    counts = dict.fromkeys([s.value for s in ApplicationStatus], 0)
    for status, n in db.execute(
        select(Application.status, func.count(Application.id))
        .where(Application.tenant_id == tenant.id)
        .group_by(Application.status)
    ):
        counts[status] = n
    return counts


# ------------------------------------------------------------------ deletion of expired data
def purge_expired(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Delete drafts past their expiry and submissions past their retention period. A shorter
    retention setting also applies to submissions that already exist (a longer one does not stretch
    what applicants were told). Logs counts only."""
    now = now or utcnow()
    drafts = db.execute(
        delete(Application).where(
            Application.status == ApplicationStatus.draft.value, Application.expires_at <= now
        )
    ).rowcount
    submitted = db.execute(
        delete(Application).where(
            Application.status != ApplicationStatus.draft.value, Application.expires_at <= now
        )
    ).rowcount
    for form in db.scalars(select(ApplicationForm)):
        cutoff = now - timedelta(days=form.retention_days)
        submitted += db.execute(
            delete(Application).where(
                Application.tenant_id == form.tenant_id,
                Application.status != ApplicationStatus.draft.value,
                Application.submitted_at <= cutoff,
            )
        ).rowcount
    db.commit()
    if drafts or submitted:
        log.info("purged %d expired draft(s) and %d expired submission(s)", drafts, submitted)
    return {"drafts": drafts, "submitted": submitted}


def purge_now(session_factory=None) -> dict[str, int]:
    """Open a session of its own and purge (used by the in-app loop, the worker and the script)."""
    from app.db.session import SessionLocal

    with (session_factory or SessionLocal)() as db:
        return purge_expired(db)


# ------------------------------------------------------------------ CSV export
def csv_safe(value) -> str:
    """Stop spreadsheet formula injection: a cell starting with = + - @ (or a tab/CR) is text."""
    text = "" if value is None else str(value)
    if text and text[0] in "=@\t\r":
        return "'" + text
    if text and text[0] in "+-" and not NUMERIC_CELL_RE.match(text):
        return "'" + text  # keeps real phone numbers such as +91 98765 43210 readable
    return text


def export_csv(applications: list[Application]) -> bytes:
    columns: dict[str, str] = {}  # field key -> header (first appearance order, latest label)
    for a in applications:
        definition = snapshot_definition(a)
        for f in definition.fields() if definition else []:
            columns[f.key] = f.label
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        ["Reference", "Status", "Submitted at", *columns.values(), "Documents ticked", "Staff note"]
    )
    for a in applications:
        definition = snapshot_definition(a)
        labels = {c.key: c.label for c in definition.checklist} if definition else {}
        ticked = "; ".join(labels.get(k, k) for k, v in (a.checklist or {}).items() if v)
        sent = as_utc(a.submitted_at)
        row = [a.ref, a.status, sent.isoformat() if sent else ""]
        for key in columns:
            value = a.answers.get(key)
            row.append("Yes" if value is True else "No" if value is False else value or "")
        writer.writerow([csv_safe(c) for c in [*row, ticked, a.staff_note or ""]])
    # UTF-8 with a BOM: Excel on Windows then shows Tamil/Hindi names correctly.
    return ("\ufeff" + out.getvalue()).encode("utf-8")
