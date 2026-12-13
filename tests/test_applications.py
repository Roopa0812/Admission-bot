"""Phase 7: guided application form, document checklist, consent and retention."""

import csv
import io
import logging
import uuid
from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core import tokens
from app.db.models import Application, ApplicationForm, ChatMessage, InstitutionType, Tenant
from app.services import applications as svc
from tests.test_auth import bearer, make_user

H = {"X-Admin-Key": "test-admin-key"}
BASE = "/api/v1/admin/demo/applications"
BTECH = "B.Tech (first year)"
NRI = "NRI / foreign national"

GOOD = {
    "full_name": "Asha Raman",
    "email": "asha.raman@example.test",
    "phone": "+91 98765 43210",
    "date_of_birth": "2008-05-17",
    "programme": BTECH,
    "course": "Computer Science",
    "last_percentage": "87.5",
    "declaration": True,
}


# ------------------------------------------------------------------ helpers
@pytest.fixture()
def tenant(make_tenant):
    return make_tenant("demo")


def save_form(client, headers=H, **over):
    cur = client.get(f"{BASE}/form", headers=headers).json()
    body = {
        k: cur[k]
        for k in ("is_enabled", "title", "intro", "consent_text", "retention_days", "definition")
    }
    body["is_enabled"] = True
    body.update(over)
    return client.put(f"{BASE}/form", json=body, headers=headers)


@pytest.fixture()
def site(client, tenant):
    """An institution whose application form is open (starter form, default settings)."""
    assert save_form(client).status_code == 200
    return tenant


def pub(site, path):
    return f"/api/v1/public/{site.site_key}/apply{path}"


def begin(client, site, version=1):
    r = client.post(pub(site, "/start"), json={"consent": True, "consent_version": version})
    assert r.status_code == 201, r.text
    return {"X-Application-Token": r.json()["token"]}, r.json()


def put_answers(client, site, h, answers=None, checklist=None):
    return client.put(
        pub(site, "/application"),
        json={"answers": GOOD if answers is None else answers, "checklist": checklist or {}},
        headers=h,
    )


def submit(client, site, h, **body):
    return client.post(pub(site, "/application/submit"), json=body, headers=h)


def filled_and_submitted(client, site, answers=None, checklist=None):
    h, info = begin(client, site)
    r = submit(client, site, h, answers=answers or GOOD, checklist=checklist or {})
    assert r.status_code == 200, r.text
    return h, info


def rows(session_factory):
    with session_factory() as db:
        return list(db.scalars(select(Application)))


def set_dates(session_factory, application_id, **dates):
    with session_factory() as db:
        a = db.get(Application, uuid.UUID(str(application_id)))
        for k, v in dates.items():
            setattr(a, k, v)
        db.commit()


def find(session_factory, ref):
    with session_factory() as db:
        return db.scalar(select(Application).where(Application.ref == ref))


# ------------------------------------------------------------------ form definition
@pytest.mark.parametrize("kind", [t.value for t in InstitutionType])
def test_starter_form_is_valid_for_every_institution_type(kind):
    definition = svc.FormDefinition.model_validate(svc.starter_definition(kind))
    assert definition.fields() and any(f.use_as == "name" for f in definition.fields())


def field(key="f1", **kw):
    return {"key": key, "label": "Field", "type": "text", **kw}


def form_of(*fields, checklist=()):
    return {"steps": [{"title": "S", "fields": list(fields)}], "checklist": list(checklist)}


@pytest.mark.parametrize(
    "definition",
    [
        form_of(field("a"), field("a")),  # duplicate key
        form_of(field("Bad Key")),  # not a valid key
        form_of(field(type="select")),  # choice without options
        form_of(field(type="select", options=["only one"])),
        form_of(field(type="select", options=["A", "a"])),  # same option twice
        form_of(field(options=["x", "y"])),  # options on a text field
        form_of(field(type="number", min_value=5, max_value=1)),
        form_of(field(max_length=50, type="date")),  # length limit on a date
        form_of(field(type="email", use_as="name")),  # name must be a text field
        form_of(field("a", use_as="name"), field("b", use_as="name")),  # two names
        form_of(field("a", show_if={"field": "b", "equals": "x"}), field("b")),  # not earlier
        form_of(field("a"), field("b", show_if={"field": "a", "equals": "x"})),  # text trigger
        form_of(field("a", type="select", options=["x", "y"]),
                field("b", show_if={"field": "a", "equals": "z"})),  # not an option
        form_of(field("a", type="checkbox"), field("b", show_if={"field": "a", "equals": "yes"})),
        form_of(field(), checklist=[{"key": "c", "label": "Doc", "show_if":
                                     {"field": "ghost", "equals": "x"}}]),
        form_of(field(), checklist=[{"key": "c", "label": "A"}, {"key": "c", "label": "B"}]),
        {"steps": [], "checklist": []},
        form_of(*[field(f"f{i}") for i in range(16)]),  # more than 15 fields in a step
        form_of(field(unknown_setting=True)),
    ],
)
def test_bad_form_definitions_are_rejected(definition):
    with pytest.raises(ValidationError):
        svc.FormDefinition.model_validate(definition)


def test_fields_in_total_are_capped():
    steps = [
        {"title": f"S{i}", "fields": [field(f"f{i}_{n}") for n in range(15)]} for i in range(3)
    ]
    with pytest.raises(ValidationError):
        svc.FormDefinition.model_validate({"steps": steps})


# ------------------------------------------------------------------ validating values
def fd(type_, **kw):
    return svc.FieldDef(key="x", label="X", type=type_, **kw)


@pytest.mark.parametrize(
    ("type_", "kw", "value", "ok"),
    [
        ("email", {}, "a@b.co", True),
        ("email", {}, "not-an-email", False),
        ("phone", {}, "+91 98765 43210", True),
        ("phone", {}, "98765-43210", True),
        ("phone", {}, "call me", False),
        ("phone", {}, "12", False),
        ("number", {"min_value": 0, "max_value": 100}, "87.5", True),
        ("number", {"min_value": 0, "max_value": 100}, "101", False),
        ("number", {}, "NaN", False),
        ("number", {}, "Infinity", False),
        ("number", {}, "1e5", True),
        ("number", {}, "12abc", False),
        ("date", {}, "2008-05-17", True),
        ("date", {}, "2008-02-30", False),
        ("date", {}, "20080517", False),  # only YYYY-MM-DD
        ("date", {}, "1800-01-01", False),
        ("select", {"options": ["A", "B"]}, "A", True),
        ("select", {"options": ["A", "B"]}, "C", False),
        ("text", {"max_length": 5}, "abcdef", False),
        ("text", {}, "line\x00break", False),
        ("text", {}, "two\nlines", False),  # single-line fields refuse line breaks
        ("textarea", {}, "two\nlines", True),
        ("text", {}, "அசோக் குமார்", True),  # Tamil
        ("text", {}, "आशा रमन", True),  # Hindi
    ],
)
def test_validate_value(type_, kw, value, ok):
    f = fd(type_, **kw)
    if ok:
        assert svc.validate_value(f, value) == value.strip()
    else:
        with pytest.raises(ValueError):
            svc.validate_value(f, value)


def test_validate_value_empty_wrong_type_and_checkbox():
    assert svc.validate_value(fd("text"), "   ") is None
    assert svc.validate_value(fd("text"), None) is None
    for bad in (5, ["a"], {"a": 1}, True):
        with pytest.raises(ValueError):
            svc.validate_value(fd("text"), bad)
    box = fd("checkbox")
    assert svc.validate_value(box, True) is True
    assert svc.validate_value(box, None) is False
    with pytest.raises(ValueError):
        svc.validate_value(box, "yes")


def test_error_messages_never_repeat_the_value():
    secret = "super.secret.value@@"
    for f in (fd("email"), fd("phone"), fd("number"), fd("date"), fd("select", options=["A", "B"])):
        with pytest.raises(ValueError) as e:
            svc.validate_value(f, secret)
        assert secret not in str(e.value)


def test_process_answers_drops_unknown_and_hidden_and_enforces_required_only_when_final():
    definition = svc.FormDefinition.model_validate(
        form_of(
            field("kind", type="select", options=["a", "b"], required=True),
            field("extra", required=True, show_if={"field": "kind", "equals": "b"}),
            field("must", type="checkbox", required=True),
        )
    )
    clean, errors = svc.process_answers(
        definition, {"kind": "a", "extra": "hidden text", "ghost": "x"}, final=False
    )
    assert clean == {"kind": "a", "must": False} and errors == {}  # hidden + unknown dropped
    _, errors = svc.process_answers(definition, {"kind": "a"}, final=True)
    assert set(errors) == {"must"}  # 'extra' is hidden, so not required
    _, errors = svc.process_answers(definition, {"kind": "b", "must": True}, final=True)
    assert set(errors) == {"extra"}


# ------------------------------------------------------------------ tokens
def test_application_tokens_roundtrip_and_cannot_be_confused_with_chat_tokens():
    app_id, tenant_id, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    secret = "k" * 40
    token = tokens.issue_application_token(app_id, tenant_id, secret, 60)
    assert tokens.verify_application_token(token, tenant_id, secret) == app_id
    with pytest.raises(tokens.TokenError):
        tokens.verify_application_token(token, other, secret)  # another institution
    with pytest.raises(tokens.TokenError):
        tokens.verify_application_token(token, tenant_id, "z" * 40)  # other secret
    with pytest.raises(tokens.TokenError):
        tokens.verify_application_token(token[:-2] + "xx", tenant_id, secret)  # tampered
    chat_token = tokens.issue_token(app_id, tenant_id, secret, 60)
    with pytest.raises(tokens.TokenError):
        tokens.verify_application_token(chat_token, tenant_id, secret)
    with pytest.raises(tokens.TokenError):
        tokens.verify_token(token, tenant_id, secret)  # and the other way round
    expired = tokens.issue_application_token(app_id, tenant_id, secret, -5)
    with pytest.raises(tokens.TokenError):
        tokens.verify_application_token(expired, tenant_id, secret)


# ------------------------------------------------------------------ public flow
def test_config_tells_the_chat_page_whether_applications_are_open(client, tenant):
    cfg = lambda: client.get(f"/api/v1/public/{tenant.site_key}/config").json()  # noqa: E731
    assert cfg()["applications_open"] is False
    save_form(client)
    assert cfg()["applications_open"] is True
    save_form(client, is_enabled=False)
    assert cfg()["applications_open"] is False


def test_form_is_hidden_until_staff_open_it(client, tenant):
    assert client.get(pub(tenant, "/form")).status_code == 404
    save_form(client, is_enabled=False)
    assert client.get(pub(tenant, "/form")).status_code == 404
    save_form(client)
    r = client.get(pub(tenant, "/form"))
    assert r.status_code == 200
    body = r.json()
    assert body["steps"][0]["title"] == "About you"
    assert "90 days" in body["retention_notice"] and "14 days" in body["retention_notice"]
    assert body["consent_version"] == 1 and "may store" in body["consent_text"]


def test_nothing_is_stored_without_consent(client, site, session_factory):
    body = {"consent": False, "consent_version": 1}
    assert client.post(pub(site, "/start"), json=body).status_code == 422
    assert client.post(pub(site, "/start"), json={"consent_version": 1}).status_code == 422
    assert client.post(pub(site, "/start"), json={"consent": True, "consent_version": 9}).status_code == 409
    assert rows(session_factory) == []


def test_start_records_consent_and_a_draft_expiry(client, site, session_factory, settings):
    _, info = begin(client, site)
    (a,) = rows(session_factory)
    assert a.status == "draft" and a.ref == info["ref"] and a.ref.startswith("APP-")
    assert a.consent_version == 1 and a.consent_at is not None
    assert "may store" in a.form_snapshot["consent_text"]
    left = svc.as_utc(a.expires_at) - svc.utcnow()
    assert timedelta(days=settings.application_draft_days - 1) < left <= timedelta(
        days=settings.application_draft_days
    )


def test_token_is_required_and_checked(client, site, settings):
    url = pub(site, "/application")
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"X-Application-Token": "junk"}).status_code == 401
    h, _ = begin(client, site)
    assert client.get(url, headers=h).status_code == 200
    chat = tokens.issue_token(uuid.uuid4(), site.id, settings.secret_key, 600)
    assert client.get(url, headers={"X-Application-Token": chat}).status_code == 401


def test_token_of_another_institution_is_refused(client, site, make_tenant, session_factory):
    other = make_tenant("other")
    h, _ = begin(client, site)
    # the same token presented to a different institution's site key
    r = client.get(pub(other, "/application"), headers=h)
    assert r.status_code == 401


def test_save_and_resume_a_draft(client, site):
    h, info = begin(client, site)
    partial = {"full_name": "Asha Raman", "programme": BTECH}
    assert put_answers(client, site, h, partial, {"marksheet_10": True}).status_code == 200
    r = client.get(pub(site, "/application"), headers=h)
    body = r.json()
    assert body["ref"] == info["ref"] and body["submitted"] is False
    assert body["answers"]["full_name"] == "Asha Raman"
    assert body["checklist"]["marksheet_10"] is True
    assert body["form"]["steps"] and body["form_changed"] is False


def test_invalid_values_are_rejected_and_nothing_is_saved(client, site, session_factory):
    h, _ = begin(client, site)
    r = put_answers(client, site, h, {"email": "nope", "phone": "abc", "full_name": "Asha"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert set(detail["errors"]) == {"email", "phone"}
    assert "nope" not in r.text  # the value is never echoed back
    (a,) = rows(session_factory)
    assert a.answers == {}


def test_unknown_and_hidden_answers_are_not_stored(client, site, session_factory):
    h, _ = begin(client, site)
    answers = {**GOOD, "ghost": "should vanish", "marksheet_10": True}
    assert put_answers(client, site, h, answers, {"nonsense": True, "marksheet_10": True}).status_code == 200
    (a,) = rows(session_factory)
    assert "ghost" not in a.answers
    assert "nonsense" not in a.checklist
    assert a.checklist["marksheet_10"] is True
    assert a.checklist["marksheet_12"] is False  # visible for B.Tech, not ticked


def test_oversized_answers_are_refused(client, site):
    h, _ = begin(client, site)
    r = put_answers(client, site, h, {"full_name": "x" * 6000})
    assert r.status_code == 422
    r = put_answers(client, site, h, {f"k{i}": "v" for i in range(81)})
    assert r.status_code == 422


def test_submit_requires_required_fields(client, site, session_factory):
    h, _ = begin(client, site)
    r = submit(client, site, h, answers={"full_name": "Asha"})
    assert r.status_code == 422
    errors = r.json()["detail"]["errors"]
    assert {"email", "phone", "programme", "declaration"} <= set(errors)
    assert rows(session_factory)[0].status == "draft"


def test_submit_success_returns_reference_documents_and_sets_retention(
    client, site, session_factory
):
    h, info = begin(client, site)
    r = submit(client, site, h, answers=GOOD, checklist={"marksheet_10": True, "id_proof": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ref"] == info["ref"] and info["ref"] in out["message"]
    assert out["retention_days"] == 90
    docs = {d["key"]: d for d in out["documents"]}
    assert set(docs) == {
        "marksheet_10", "marksheet_12", "entrance_score", "transfer_certificate",
        "id_proof", "photos",
    }  # only what applies to B.Tech
    assert docs["marksheet_10"]["have"] and docs["id_proof"]["have"] and not docs["photos"]["have"]
    a = find(session_factory, info["ref"])
    assert a.status == "new" and a.submitted_at is not None
    assert abs((svc.as_utc(a.expires_at) - svc.as_utc(a.submitted_at)) - timedelta(days=90)) < timedelta(seconds=5)
    assert a.form_snapshot["definition"]["steps"] and a.form_snapshot["title"]


def test_conditional_documents_follow_the_answers(client, site):
    h, _ = begin(client, site)
    out = submit(client, site, h, answers={**GOOD, "programme": NRI}).json()
    keys = {d["key"] for d in out["documents"]}
    assert "passport_visa" in keys and "marksheet_12" not in keys


def test_cannot_submit_twice_or_edit_after_submitting(client, site):
    h, _ = filled_and_submitted(client, site)
    assert submit(client, site, h, answers=GOOD).status_code == 409
    assert put_answers(client, site, h).status_code == 409
    body = client.get(pub(site, "/application"), headers=h).json()
    assert body["submitted"] is True and body["documents"]
    assert "answers" not in body  # personal data is not handed back after submitting


def test_submitting_a_stored_draft_without_resending_answers(client, site):
    h, _ = begin(client, site)
    assert put_answers(client, site, h).status_code == 200
    assert submit(client, site, h).status_code == 200


def test_applicant_can_delete_their_own_data_before_and_after_submitting(
    client, site, session_factory
):
    h, _ = begin(client, site)
    assert client.delete(pub(site, "/application"), headers=h).status_code == 204
    assert rows(session_factory) == []
    assert client.get(pub(site, "/application"), headers=h).status_code == 401  # link is dead

    h2, _ = filled_and_submitted(client, site)
    assert len(rows(session_factory)) == 1
    assert client.delete(pub(site, "/application"), headers=h2).status_code == 204
    assert rows(session_factory) == []


def test_expired_data_is_unreachable_even_before_the_purge_runs(client, site, session_factory):
    h, info = begin(client, site)
    set_dates(session_factory, find(session_factory, info["ref"]).id,
              expires_at=svc.utcnow() - timedelta(minutes=1))
    assert client.get(pub(site, "/application"), headers=h).status_code == 401
    assert put_answers(client, site, h).status_code == 401


def test_changed_consent_text_must_be_accepted_again(client, site):
    cur = client.get(f"{BASE}/form", headers=H).json()
    save_form(client, consent_text=cur["consent_text"] + " We also share it with the registrar.")
    assert client.post(pub(site, "/start"), json={"consent": True, "consent_version": 1}).status_code == 409
    assert client.get(pub(site, "/form")).json()["consent_version"] == 2
    begin(client, site, version=2)


def test_a_draft_keeps_the_consent_and_retention_it_was_started_under(
    client, site, session_factory
):
    h, info = begin(client, site)
    cur = client.get(f"{BASE}/form", headers=H).json()
    save_form(client, consent_text=cur["consent_text"] + " New wording that arrived later.",
              retention_days=365)
    r = submit(client, site, h, answers=GOOD)
    assert r.status_code == 200
    a = find(session_factory, info["ref"])
    assert "New wording" not in a.form_snapshot["consent_text"]
    assert a.consent_version == 1
    assert r.json()["retention_days"] == 90  # promised 90 at start; a longer setting never extends it


def test_a_shorter_retention_setting_applies_to_open_drafts(client, site):
    h, _ = begin(client, site)
    save_form(client, retention_days=30)
    assert submit(client, site, h, answers=GOOD).json()["retention_days"] == 30


def test_closing_the_form_stops_drafts(client, site):
    h, _ = begin(client, site)
    save_form(client, is_enabled=False)
    assert put_answers(client, site, h).status_code == 409
    assert client.get(pub(site, "/application"), headers=h).status_code == 409
    assert client.post(pub(site, "/start"), json={"consent": True, "consent_version": 1}).status_code == 404


def test_form_edits_flag_open_drafts(client, site):
    h, _ = begin(client, site)
    cur = client.get(f"{BASE}/form", headers=H).json()
    cur["definition"]["steps"][1]["fields"].append(
        {"key": "hobby", "label": "Hobby", "type": "text", "required": False, "help": "",
         "options": [], "max_length": None, "min_value": None, "max_value": None,
         "use_as": None, "show_if": None}
    )
    assert save_form(client, definition=cur["definition"]).status_code == 200
    body = client.get(pub(site, "/application"), headers=h).json()
    assert body["form_changed"] is True


def test_only_allowed_websites_may_use_the_form(client, site):
    r = client.get(pub(site, "/form"), headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post(pub(site, "/start"), json={"consent": True, "consent_version": 1},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_starting_many_applications_is_rate_limited(client, site, settings):
    settings.application_new_drafts_per_hour_per_ip = 2
    begin(client, site)
    begin(client, site)
    r = client.post(pub(site, "/start"), json={"consent": True, "consent_version": 1})
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_open_drafts_are_capped_per_institution(client, site, settings):
    settings.max_open_drafts_per_tenant = 2
    begin(client, site)
    begin(client, site)
    r = client.post(pub(site, "/start"), json={"consent": True, "consent_version": 1})
    assert r.status_code == 503


def test_saving_is_rate_limited_per_application(client, site, settings):
    settings.application_writes_per_minute = 3
    h, _ = begin(client, site)
    codes = [put_answers(client, site, h, {"full_name": "Asha"}).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


# ------------------------------------------------------------------ privacy
def test_personal_data_never_reaches_logs_the_model_or_chat_history(
    client, site, caplog, llm, session_factory
):
    caplog.set_level(logging.DEBUG)
    needle_mail, needle_name = "needle.unique@example.test", "Zorblax Quillfeather"
    answers = {**GOOD, "email": needle_mail, "full_name": needle_name}
    h, _ = begin(client, site)
    put_answers(client, site, h, answers)
    put_answers(client, site, h, {**answers, "email": "broken"})  # a validation failure too
    submit(client, site, h, answers=answers)
    client.get(f"{BASE}/export.csv", headers=H)
    client.get(BASE, headers=H)
    client.delete(pub(site, "/application"), headers=h)
    for record in caplog.records:
        text = record.getMessage() + (record.exc_text or "")
        assert needle_mail not in text and needle_name not in text and "Quillfeather" not in text
    assert llm.calls == 0  # the model server never sees an answer
    with session_factory() as db:
        assert db.scalar(select(func.count(ChatMessage.id))) == 0


# ------------------------------------------------------------------ staff: designing the form
def test_staff_see_a_starter_form_before_anything_is_saved(client, tenant):
    body = client.get(f"{BASE}/form", headers=H).json()
    assert body["exists"] is False and body["is_enabled"] is False
    assert body["retention_days"] == 90 and body["version"] == 0
    assert body["definition"]["steps"][0]["fields"][0]["key"] == "full_name"
    assert "may store" in body["consent_text"] and "Demo" in body["consent_text"]


def test_hospital_and_school_get_their_own_starter(client, session_factory, make_tenant):
    for slug, kind, first_key in (("hosp", "hospital", "full_name"), ("sch", "school", "student_name")):
        t = make_tenant(slug)
        with session_factory() as db:
            db.get(Tenant, t.id).institution_type = kind
            db.commit()
        body = client.get(f"/api/v1/admin/{slug}/applications/form", headers=H).json()
        assert body["definition"]["steps"][0]["fields"][0]["key"] == first_key
    assert any(
        f["key"] == "department"
        for s in client.get("/api/v1/admin/hosp/applications/form", headers=H).json()["definition"]["steps"]
        for f in s["fields"]
    )


def test_saving_the_form_versions_it_and_bumps_consent_only_when_the_wording_changes(
    client, tenant
):
    first = save_form(client).json()
    assert first["exists"] and first["version"] == 1 and first["consent_version"] == 1
    again = save_form(client).json()
    assert again["version"] == 1  # nothing changed
    changed = client.get(f"{BASE}/form", headers=H).json()
    changed["definition"]["steps"][0]["title"] = "Who you are"
    v2 = save_form(client, definition=changed["definition"]).json()
    assert v2["version"] == 2 and v2["consent_version"] == 1
    v3 = save_form(client, retention_days=120).json()
    assert v3["retention_days"] == 120 and v3["version"] == 2 and v3["consent_version"] == 1
    v4 = save_form(client, consent_text="A brand new consent wording for applicants.").json()
    assert v4["consent_version"] == 2


@pytest.mark.parametrize(
    "patch",
    [
        {"retention_days": 7},
        {"retention_days": 4000},
        {"consent_text": "too short"},
        {"title": ""},
        {"definition": {"steps": [], "checklist": []}},
    ],
)
def test_form_validation_errors(client, tenant, patch):
    assert save_form(client, **patch).status_code == 422


def test_duplicate_keys_are_reported_in_words(client, tenant):
    cur = client.get(f"{BASE}/form", headers=H).json()
    cur["definition"]["steps"][0]["fields"][1]["key"] = "full_name"
    r = save_form(client, definition=cur["definition"])
    assert r.status_code == 422
    assert "share one" in str(r.json()["detail"])


# ------------------------------------------------------------------ staff: roles and tenants
@pytest.fixture()
def staff(client, session_factory, tenant):
    out = {}
    for role in ("owner", "admin", "staff"):
        make_user(session_factory, tenant, f"{role}@demo.test", role)
        out[role] = bearer(client, f"{role}@demo.test")
    return out


def test_role_matrix(client, site, staff):
    h, info = filled_and_submitted(client, site)
    app_id = find_id(client, staff["staff"], info["ref"])
    assert client.get(f"{BASE}/form", headers=staff["staff"]).status_code == 200
    assert client.get(BASE, headers=staff["staff"]).status_code == 200
    assert client.get(f"{BASE}/{app_id}", headers=staff["staff"]).status_code == 200
    assert client.patch(f"{BASE}/{app_id}", json={"status": "in_review"}, headers=staff["staff"]).status_code == 200
    body = client.get(f"{BASE}/form", headers=staff["staff"]).json()
    put = {k: body[k] for k in ("is_enabled", "title", "intro", "consent_text", "retention_days", "definition")}
    assert client.put(f"{BASE}/form", json=put, headers=staff["staff"]).status_code == 403
    assert client.get(f"{BASE}/export.csv", headers=staff["staff"]).status_code == 403
    assert client.delete(f"{BASE}/{app_id}", headers=staff["staff"]).status_code == 403
    assert client.put(f"{BASE}/form", json=put, headers=staff["admin"]).status_code == 200
    assert client.get(f"{BASE}/export.csv", headers=staff["admin"]).status_code == 200
    assert client.get(BASE).status_code == 401


def find_id(client, headers, ref):
    items = client.get(BASE, headers=headers).json()["items"]
    return next(i["id"] for i in items if i["ref"] == ref)


def test_staff_of_another_institution_cannot_read_applications(
    client, site, staff, session_factory, make_tenant
):
    _, info = filled_and_submitted(client, site)
    app_id = find_id(client, staff["admin"], info["ref"])
    other = make_tenant("other")
    make_user(session_factory, other, "boss@other.test", "owner")
    theirs = bearer(client, "boss@other.test")
    assert client.get(BASE, headers=theirs).status_code == 404  # not their institution
    # even with their own slug, the id of someone else's application is unknown
    assert client.get(f"/api/v1/admin/other/applications/{app_id}", headers=theirs).status_code == 404
    assert client.delete(f"/api/v1/admin/other/applications/{app_id}", headers=theirs).status_code == 404
    assert client.get("/api/v1/admin/other/applications", headers=theirs).json()["items"] == []


# ------------------------------------------------------------------ staff: submissions
def test_list_hides_drafts_and_shows_counts(client, site):
    begin(client, site)  # an unfinished draft
    filled_and_submitted(client, site)
    out = client.get(BASE, headers=H).json()
    assert out["total"] == 1 and len(out["items"]) == 1
    assert out["open_drafts"] == 1 and out["counts"]["new"] == 1
    assert "draft" not in out["counts"]
    item = out["items"][0]
    assert item["name"] == "Asha Raman" and item["email"] == GOOD["email"]
    assert item["phone"] == GOOD["phone"] and item["status"] == "new"
    assert item["documents_total"] == 6 and item["documents_ready"] == 0


def test_drafts_cannot_be_opened_or_changed_by_staff(client, site, session_factory):
    _, info = begin(client, site)
    draft_id = find(session_factory, info["ref"]).id
    assert client.get(f"{BASE}/{draft_id}", headers=H).status_code == 404
    assert client.patch(f"{BASE}/{draft_id}", json={"status": "done"}, headers=H).status_code == 404
    assert client.delete(f"{BASE}/{draft_id}", headers=H).status_code == 404


def test_filter_search_and_paging(client, site):
    for name in ("Asha Raman", "Bala Kumar", "Chitra Devi"):
        filled_and_submitted(client, site, answers={**GOOD, "full_name": name,
                                                    "email": f"{name.split()[0].lower()}@example.test"})
    all_ = client.get(BASE, headers=H).json()
    assert all_["total"] == 3
    assert [i["name"] for i in client.get(f"{BASE}?q=bala", headers=H).json()["items"]] == ["Bala Kumar"]
    ref = all_["items"][0]["ref"]
    assert client.get(f"{BASE}?q={ref.lower()}", headers=H).json()["total"] == 1
    assert client.get(f"{BASE}?q=chitra@example", headers=H).json()["total"] == 1
    page = client.get(f"{BASE}?limit=2&offset=2", headers=H).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    app_id = all_["items"][0]["id"]
    client.patch(f"{BASE}/{app_id}", json={"status": "done"}, headers=H)
    assert client.get(f"{BASE}?status=done", headers=H).json()["total"] == 1
    assert client.get(f"{BASE}?status=draft", headers=H).status_code == 422
    assert client.get(f"{BASE}?status=bogus", headers=H).status_code == 422


def test_detail_uses_the_labels_the_applicant_saw_even_after_the_form_changes(client, site):
    _, info = filled_and_submitted(client, site, checklist={"marksheet_10": True})
    cur = client.get(f"{BASE}/form", headers=H).json()
    cur["definition"]["steps"][0]["fields"][0]["label"] = "Legal name"
    save_form(client, definition=cur["definition"])
    app_id = find_id(client, H, info["ref"])
    d = client.get(f"{BASE}/{app_id}", headers=H).json()
    labels = [f["label"] for s in d["steps"] for f in s["fields"]]
    assert "Full name" in labels and "Legal name" not in labels
    assert d["steps"][0]["title"] == "About you"
    docs = {x["key"]: x for x in d["documents"]}
    assert docs["marksheet_10"]["have"] is True and docs["marksheet_10"]["required"] is True
    assert "may store" in d["consent_text"] and d["consent_version"] == 1 and d["consent_at"]
    declaration = next(f for s in d["steps"] for f in s["fields"] if f["key"] == "declaration")
    assert declaration["value"] is True


def test_review_status_and_notes(client, site):
    _, info = filled_and_submitted(client, site)
    app_id = find_id(client, H, info["ref"])
    r = client.patch(f"{BASE}/{app_id}", json={"status": "needs_info", "staff_note": " Call back "}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "needs_info" and r.json()["staff_note"] == "Call back"
    r = client.patch(f"{BASE}/{app_id}", json={"status": "in_review"}, headers=H)
    assert r.json()["staff_note"] == "Call back"  # untouched when not sent
    r = client.patch(f"{BASE}/{app_id}", json={"staff_note": ""}, headers=H)
    assert r.json()["staff_note"] is None and r.json()["status"] == "in_review"
    assert client.patch(f"{BASE}/{app_id}", json={"status": "draft"}, headers=H).status_code == 422
    assert client.patch(f"{BASE}/{app_id}", json={"status": "bogus"}, headers=H).status_code == 422
    assert client.patch(f"{BASE}/{app_id}", json={"staff_note": "x" * 1001}, headers=H).status_code == 422
    assert client.patch(f"{BASE}/{uuid.uuid4()}", json={"status": "done"}, headers=H).status_code == 404


def test_admin_deletes_a_submission(client, site, session_factory):
    h, info = filled_and_submitted(client, site)
    app_id = find_id(client, H, info["ref"])
    assert client.delete(f"{BASE}/{app_id}", headers=H).status_code == 204
    assert rows(session_factory) == []
    assert client.get(f"{BASE}/{app_id}", headers=H).status_code == 404
    assert client.get(pub(site, "/application"), headers=h).status_code == 401


# ------------------------------------------------------------------ CSV
def test_csv_export_is_excel_friendly_and_safe(client, site):
    evil = "=HYPERLINK(\"http://evil.test\",\"click\")"
    filled_and_submitted(client, site, answers={**GOOD, "full_name": evil},
                         checklist={"marksheet_10": True, "id_proof": True})
    filled_and_submitted(client, site, answers={**GOOD, "full_name": "அசோக் குமார்"})
    r = client.get(f"{BASE}/export.csv", headers=H)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="applications-demo.csv"' == r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"
    assert r.content.startswith(b"\xef\xbb\xbf")  # BOM: Excel shows Tamil/Hindi correctly
    table = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    header, body = table[0], table[1:]
    assert header[:3] == ["Reference", "Status", "Submitted at"]
    assert "Full name" in header and "Documents ticked" in header and header[-1] == "Staff note"
    name_col, phone_col = header.index("Full name"), header.index("Mobile number")
    names = [row[name_col] for row in body]
    assert "அசோக் குமார்" in names
    assert not any(n.startswith("=") for n in names)  # formula neutralised
    assert any(n.startswith("'=") for n in names)
    assert all(row[phone_col] == "+91 98765 43210" for row in body)  # a real phone stays as typed
    ticked = [row[header.index("Documents ticked")] for row in body]
    assert any("10th standard mark sheet" in t and "Identity proof" in t for t in ticked)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=1+1", "'=1+1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tcmd", "'\tcmd"),
        ("+cmd|' /C calc'!A0", "'+cmd|' /C calc'!A0"),
        ("-2+3+cmd", "'-2+3+cmd"),
        ("+91 98765 43210", "+91 98765 43210"),
        ("-5", "-5"),
        ("plain", "plain"),
        ("", ""),
        (None, ""),
        (True, "True"),
    ],
)
def test_csv_safe(raw, expected):
    assert svc.csv_safe(raw) == expected


# ------------------------------------------------------------------ retention: purge
def test_purge_deletes_expired_drafts_and_submissions_only(client, site, session_factory):
    _, fresh = begin(client, site)
    _, old_draft = begin(client, site)
    _, kept = filled_and_submitted(client, site)
    _, gone = filled_and_submitted(client, site)
    set_dates(session_factory, find(session_factory, old_draft["ref"]).id,
              expires_at=svc.utcnow() - timedelta(minutes=1))
    set_dates(session_factory, find(session_factory, gone["ref"]).id,
              expires_at=svc.utcnow() - timedelta(minutes=1))
    with session_factory() as db:
        counts = svc.purge_expired(db)
    assert counts == {"drafts": 1, "submitted": 1}
    left = {a.ref for a in rows(session_factory)}
    assert left == {fresh["ref"], kept["ref"]}


def test_purge_applies_a_shortened_retention_to_existing_submissions(client, site, session_factory):
    _, info = filled_and_submitted(client, site)
    a = find(session_factory, info["ref"])
    set_dates(session_factory, a.id, submitted_at=svc.utcnow() - timedelta(days=40))
    with session_factory() as db:
        assert svc.purge_expired(db) == {"drafts": 0, "submitted": 0}  # 40 < 90 days
    save_form(client, retention_days=30)
    with session_factory() as db:
        assert svc.purge_expired(db) == {"drafts": 0, "submitted": 1}
    assert rows(session_factory) == []


def test_purge_is_a_noop_on_an_empty_database_and_idempotent(session_factory):
    with session_factory() as db:
        assert svc.purge_expired(db) == {"drafts": 0, "submitted": 0}
        assert svc.purge_expired(db) == {"drafts": 0, "submitted": 0}


def test_purge_now_opens_its_own_session(client, site, session_factory):
    _, info = begin(client, site)
    set_dates(session_factory, find(session_factory, info["ref"]).id,
              expires_at=svc.utcnow() - timedelta(days=1))
    assert svc.purge_now(session_factory) == {"drafts": 1, "submitted": 0}


def test_purge_script_prints_counts_only(monkeypatch, capsys):
    from scripts import purge_applications

    monkeypatch.setattr(svc, "purge_now", lambda: {"drafts": 2, "submitted": 3})
    purge_applications.main()
    assert capsys.readouterr().out.strip() == "Deleted 2 expired draft(s) and 3 expired submission(s)."


def test_background_purge_loop_runs_inside_the_app(monkeypatch, settings):
    import time

    from fastapi.testclient import TestClient

    import app.main as main

    calls = []
    monkeypatch.setattr(svc, "purge_now", lambda *a, **k: calls.append(1) or {})
    monkeypatch.setattr(main, "get_settings", lambda: settings.model_copy(update={"purge_interval_minutes": 60}))
    with TestClient(main.create_app()):
        for _ in range(50):
            if calls:
                break
            time.sleep(0.05)
    assert calls  # ran once at start-up


def test_purge_loop_survives_a_failing_database(monkeypatch, settings, caplog):
    import time

    from fastapi.testclient import TestClient

    import app.main as main

    def boom(*a, **k):
        raise ConnectionError("db down")

    monkeypatch.setattr(svc, "purge_now", boom)
    monkeypatch.setattr(main, "get_settings", lambda: settings.model_copy(update={"purge_interval_minutes": 60}))
    caplog.set_level(logging.ERROR)
    with TestClient(main.create_app()):
        for _ in range(60):
            if "application purge failed" in caplog.text:
                break
            time.sleep(0.05)
    assert "application purge failed" in caplog.text  # logged, loop did not crash the app


def test_applications_table_has_a_unique_reference_per_institution(session_factory, make_tenant):
    t = make_tenant("dup")
    now = svc.utcnow()
    with session_factory() as db:
        for _ in range(2):
            db.add(Application(tenant_id=t.id, ref="APP-SAME", consent_at=now, expires_at=now))
        with pytest.raises(Exception):  # noqa: B017 - IntegrityError
            db.commit()


def test_form_row_is_unique_per_institution(session_factory, make_tenant):
    t = make_tenant("dup2")
    with session_factory() as db:
        for _ in range(2):
            db.add(ApplicationForm(tenant_id=t.id, title="t", consent_text="c", definition={}))
        with pytest.raises(Exception):  # noqa: B017 - IntegrityError
            db.commit()


# ------------------------------------------------------------------ the visitor page
def test_chat_page_loads_the_form_script_and_stays_csp_clean(client, tenant):
    page = client.get(f"/chat?key={tenant.site_key}")
    assert page.status_code == 200
    assert '/chat-assets/apply.js' in page.text and 'id="applyBtn"' in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert " style=" not in page.text and "<script>" not in page.text  # no inline code
    js = client.get("/chat-assets/apply.js")
    assert js.status_code == 200
    source = js.text
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                      'setAttribute("style"', "localStorage"):
        assert forbidden not in source, forbidden


# ------------------------------------------------------------------ Phase 7.1: reset to the starter form
def test_reset_brings_back_the_starter_but_keeps_submissions(client, site):
    _, info = filled_and_submitted(client, site)
    cur = client.get(f"{BASE}/form", headers=H).json()
    cur["definition"]["steps"][0]["fields"][0]["label"] = "bob"  # the mistake from the screenshot
    save_form(client, definition=cur["definition"])
    assert client.delete(f"{BASE}/form", headers=H).status_code == 204
    after = client.get(f"{BASE}/form", headers=H).json()
    assert after["exists"] is False and after["is_enabled"] is False
    assert after["definition"]["steps"][0]["fields"][0]["label"] == "Full name"
    assert client.get(pub(site, "/form")).status_code == 404  # closed until staff reopen it
    app_id = find_id(client, H, info["ref"])  # the earlier submission is untouched
    assert client.get(f"{BASE}/{app_id}", headers=H).json()["steps"][0]["fields"][0]["label"] == "Full name"


def test_reset_is_admin_only_and_harmless_when_nothing_was_saved(client, tenant, staff):
    assert client.delete(f"{BASE}/form", headers=H).status_code == 204  # nothing saved yet
    assert client.delete(f"{BASE}/form", headers=staff["staff"]).status_code == 403
    assert client.delete(f"{BASE}/form").status_code == 401
    assert client.delete(f"{BASE}/form", headers=staff["admin"]).status_code == 204
