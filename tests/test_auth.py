import time

import jwt
import pytest

from app.core.jwtauth import _key
from app.core.security import hash_password
from app.db.models import Tenant, User
from app.services import accounts

PW = "Correct-Horse-9"


def make_user(session_factory, tenant, email, role="staff", password=PW, active=True):
    with session_factory() as db:
        u = User(
            tenant_id=tenant.id,
            email=email,
            password_hash=hash_password(password),
            role=role,
            is_active=active,
        )
        db.add(u)
        db.commit()
        return u


@pytest.fixture()
def tenant(make_tenant):
    return make_tenant("demo")


@pytest.fixture()
def users(session_factory, tenant):
    return {
        r: make_user(session_factory, tenant, f"{r}@demo.test", r)
        for r in ("owner", "admin", "staff")
    }


def login(client, email, password=PW):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def bearer(client, email):
    r = login(client, email)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


BASE = "/api/v1/admin/demo"


# ------------------------------------------------------------------ login
def test_login_success_returns_tokens_user_and_tenant(client, users):
    r = login(client, "OWNER@demo.test ")  # case and spaces are forgiven
    body = r.json()
    assert r.status_code == 200
    assert body["user"]["role"] == "owner" and body["tenant"]["slug"] == "demo"
    assert body["token_type"] == "bearer" and body["expires_in"] == 30 * 60
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.json()["email"] == "owner@demo.test"


def test_login_failures_are_generic(client, users, session_factory, tenant):
    make_user(session_factory, tenant, "off@demo.test", active=False)
    for email, pw in [
        ("owner@demo.test", "wrong-password"),
        ("nobody@demo.test", PW),
        ("off@demo.test", PW),
    ]:
        r = login(client, email, pw)
        assert r.status_code == 401 and r.json()["detail"] == "Incorrect email or password."


def test_login_rate_limit_per_email_and_ip(client, users):
    codes = [login(client, "owner@demo.test", "bad-password-1").status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5] == 429
    r = login(client, "owner@demo.test")
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_inactive_tenant_cannot_log_in(client, users, session_factory, tenant):
    with session_factory() as db:
        db.get(Tenant, tenant.id).is_active = False
        db.commit()
    assert login(client, "owner@demo.test").status_code == 401


# ------------------------------------------------------------------ token checks
def test_requires_valid_token_and_rejects_tampering(client, users, settings):
    assert client.get(f"{BASE}/sources").status_code == 401
    h = bearer(client, "staff@demo.test")
    assert client.get(f"{BASE}/sources", headers=h).status_code == 200
    token = h["Authorization"][7:]
    assert (
        client.get(
            f"{BASE}/sources", headers={"Authorization": f"Bearer {token[:-3]}abc"}
        ).status_code
        == 401
    )
    assert (
        client.get(f"{BASE}/sources", headers={"Authorization": "Bearer garbage"}).status_code
        == 401
    )


def test_expired_wrong_type_and_alg_none_tokens_rejected(client, users, settings):
    uid = str(users["owner"].id)
    base = {
        "iss": "admission-bot",
        "sub": uid,
        "tid": str(users["owner"].tenant_id),
        "typ": "access",
        "pv": "x",
    }
    expired = jwt.encode({**base, "exp": int(time.time()) - 5}, _key(settings.secret_key), "HS256")
    none_alg = jwt.encode({**base, "exp": int(time.time()) + 999}, None, algorithm="none")
    wrong_key = jwt.encode({**base, "exp": int(time.time()) + 999}, "other-key-" * 5, "HS256")
    for t in (expired, none_alg, wrong_key):
        assert (
            client.get(f"{BASE}/sources", headers={"Authorization": f"Bearer {t}"}).status_code
            == 401
        )
    refresh = login(client, "owner@demo.test").json()["refresh_token"]
    assert (
        client.get(f"{BASE}/sources", headers={"Authorization": f"Bearer {refresh}"}).status_code
        == 401
    )


def test_refresh_flow_and_access_token_cannot_refresh(client, users):
    tokens = login(client, "admin@demo.test").json()
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200 and r.json()["user"]["email"] == "admin@demo.test"
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]}
        ).status_code
        == 401
    )


def test_deactivating_a_user_cuts_access_immediately(client, users, session_factory):
    h = bearer(client, "staff@demo.test")
    with session_factory() as db:
        db.get(User, users["staff"].id).is_active = False
        db.commit()
    assert client.get(f"{BASE}/sources", headers=h).status_code == 401


def test_role_change_takes_effect_without_new_login(client, users, session_factory):
    h = bearer(client, "admin@demo.test")
    assert client.get(f"{BASE}/domains", headers=h).status_code == 200
    with session_factory() as db:
        db.get(User, users["admin"].id).role = "staff"
        db.commit()
    assert client.get(f"{BASE}/domains", headers=h).status_code == 403


def test_change_password_signs_out_old_tokens_and_keeps_new(client, users):
    old = login(client, "staff@demo.test").json()
    h_old = {"Authorization": f"Bearer {old['access_token']}"}
    bad = client.post(
        "/api/v1/auth/change-password",
        headers=h_old,
        json={"current_password": "nope-nope-nope", "new_password": "Another-Pass-77"},
    )
    assert bad.status_code == 403
    weak = client.post(
        "/api/v1/auth/change-password",
        headers=h_old,
        json={"current_password": PW, "new_password": "short"},
    )
    assert weak.status_code == 422
    ok = client.post(
        "/api/v1/auth/change-password",
        headers=h_old,
        json={"current_password": PW, "new_password": "Another-Pass-77"},
    )
    assert ok.status_code == 200
    assert client.get("/api/v1/auth/me", headers=h_old).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/refresh", json={"refresh_token": old["refresh_token"]}
        ).status_code
        == 401
    )
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {ok.json()['access_token']}"}
        ).status_code
        == 200
    )
    assert login(client, "staff@demo.test", "Another-Pass-77").status_code == 200


# ------------------------------------------------------------------ roles
def upload(client, headers):
    return client.post(
        f"{BASE}/sources/upload",
        files={"file": ("a.md", b"# A\n\nSome admission text here.")},
        headers=headers,
    )


def test_role_matrix(client, users):
    staff, admin, owner = (bearer(client, f"{r}@demo.test") for r in ("staff", "admin", "owner"))
    # staff: read only
    assert client.get(f"{BASE}/sources", headers=staff).status_code == 200
    assert client.get(f"{BASE}/conversations", headers=staff).status_code == 200
    assert client.get(f"{BASE}/unanswered", headers=staff).status_code == 200
    assert client.get(f"{BASE}/settings", headers=staff).status_code == 200
    assert upload(client, staff).status_code == 403
    assert client.get(f"{BASE}/users", headers=staff).status_code == 403
    assert client.put(f"{BASE}/settings", json={"bot_name": "X"}, headers=staff).status_code == 403
    assert client.get(f"{BASE}/domains", headers=staff).status_code == 403
    # admin and owner may manage the knowledge base
    assert upload(client, admin).status_code == 202
    assert client.get(f"{BASE}/domains", headers=admin).status_code == 200
    assert client.get(f"{BASE}/users", headers=owner).status_code == 200


def test_tenant_isolation_between_institutions(client, users, make_tenant, session_factory):
    other = make_tenant("other")
    make_user(session_factory, other, "boss@other.test", "owner")
    h = bearer(client, "boss@other.test")
    assert client.get("/api/v1/admin/other/sources", headers=h).status_code == 200
    assert client.get(f"{BASE}/sources", headers=h).status_code == 404  # looks like "unknown"
    assert client.get(f"{BASE}/users", headers=h).status_code == 404


def test_admin_key_works_in_dev_only(client, users, settings):
    H = {"X-Admin-Key": "test-admin-key"}
    assert client.get(f"{BASE}/sources", headers=H).status_code == 200
    assert client.get(f"{BASE}/users", headers=H).status_code == 200  # acts as owner
    assert client.get(f"{BASE}/sources", headers={"X-Admin-Key": "wrong"}).status_code == 401
    settings.app_env = "prod"
    assert client.get(f"{BASE}/sources", headers=H).status_code == 401


# ------------------------------------------------------------------ user management
def test_owner_creates_and_admin_limited_to_staff(client, users):
    owner, admin = bearer(client, "owner@demo.test"), bearer(client, "admin@demo.test")
    new = {"email": "New@Demo.test", "password": "Fresh-Pass-123", "role": "admin"}
    r = client.post(f"{BASE}/users", json=new, headers=owner)
    assert r.status_code == 201 and r.json()["email"] == "new@demo.test"
    assert client.post(f"{BASE}/users", json=new, headers=owner).status_code == 409
    assert (
        client.post(
            f"{BASE}/users", json={**new, "email": "x@demo.test"}, headers=admin
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"{BASE}/users", json={**new, "email": "x@demo.test", "role": "staff"}, headers=admin
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"{BASE}/users",
            json={**new, "email": "y@demo.test", "password": "short"},
            headers=owner,
        ).status_code
        == 422
    )
    assert (
        client.post(f"{BASE}/users", json={**new, "email": "bad-email"}, headers=owner).status_code
        == 422
    )
    assert login(client, "new@demo.test", "Fresh-Pass-123").status_code == 200


def test_admin_cannot_touch_admins_owners_or_self(client, users):
    admin = bearer(client, "admin@demo.test")
    for who in ("owner", "admin"):
        assert (
            client.patch(
                f"{BASE}/users/{users[who].id}", json={"is_active": False}, headers=admin
            ).status_code
            == 403
        )
        assert client.delete(f"{BASE}/users/{users[who].id}", headers=admin).status_code == 403
    r = client.patch(f"{BASE}/users/{users['staff'].id}", json={"role": "admin"}, headers=admin)
    assert r.status_code == 403  # admins cannot promote
    r = client.patch(f"{BASE}/users/{users['staff'].id}", json={"is_active": False}, headers=admin)
    assert r.status_code == 200 and r.json()["is_active"] is False


def test_owner_updates_resets_password_and_deletes(client, users):
    owner = bearer(client, "owner@demo.test")
    r = client.patch(
        f"{BASE}/users/{users['staff'].id}",
        json={"role": "admin", "new_password": "Reset-Pass-4567"},
        headers=owner,
    )
    assert r.status_code == 200 and r.json()["role"] == "admin"
    assert login(client, "staff@demo.test", "Reset-Pass-4567").status_code == 200
    assert (
        client.patch(
            f"{BASE}/users/{users['staff'].id}", json={"new_password": "short"}, headers=owner
        ).status_code
        == 422
    )
    assert client.patch(
        f"{BASE}/users/{users['staff'].id}", json={"role": "boss"}, headers=owner
    ).status_code in (403, 422)
    assert client.delete(f"{BASE}/users/{users['staff'].id}", headers=owner).status_code == 204
    assert client.delete(f"{BASE}/users/{users['staff'].id}", headers=owner).status_code == 404


def test_last_owner_and_self_protection(client, users):
    owner = bearer(client, "owner@demo.test")
    me = users["owner"].id
    assert (
        client.patch(f"{BASE}/users/{me}", json={"role": "admin"}, headers=owner).status_code == 403
    )  # self
    assert client.delete(f"{BASE}/users/{me}", headers=owner).status_code == 403
    # with the dev admin key (no user) the last-owner rule still protects the institution
    H = {"X-Admin-Key": "test-admin-key"}
    assert (
        client.patch(f"{BASE}/users/{me}", json={"is_active": False}, headers=H).status_code == 409
    )
    assert client.delete(f"{BASE}/users/{me}", headers=H).status_code == 409


def test_users_of_other_tenants_are_invisible(client, users, make_tenant, session_factory):
    other = make_tenant("other")
    foreign = make_user(session_factory, other, "f@other.test")
    owner = bearer(client, "owner@demo.test")
    assert (
        client.patch(
            f"{BASE}/users/{foreign.id}", json={"is_active": False}, headers=owner
        ).status_code
        == 404
    )
    emails = [u["email"] for u in client.get(f"{BASE}/users", headers=owner).json()]
    assert "f@other.test" not in emails


# ------------------------------------------------------------------ settings
def test_settings_read_and_update(client, users, session_factory, tenant):
    with session_factory() as db:
        t = db.get(Tenant, tenant.id)
        t.settings = {"domains": {"x.com": {"verified": True}}, "bot_name": "Old"}
        db.commit()
    admin, owner = bearer(client, "admin@demo.test"), bearer(client, "owner@demo.test")
    r = client.put(
        f"{BASE}/settings",
        headers=admin,
        json={"bot_name": "Admit Buddy", "welcome_message": "Hello!", "escalation_email": "a@demo.test",
              "languages": ["en", "ta"], "allowed_origins": ["https://WWW.College.edu/", "https://www.college.edu"]},
    )  # fmt: skip
    body = r.json()
    assert r.status_code == 200 and body["bot_name"] == "Admit Buddy"
    assert body["allowed_origins"] == ["https://www.college.edu"] and body["languages"] == [
        "en",
        "ta",
    ]
    with session_factory() as db:
        assert db.get(Tenant, tenant.id).settings["domains"] == {
            "x.com": {"verified": True}
        }  # kept
    assert (
        client.put(
            f"{BASE}/settings", json={"institution_name": "New Name"}, headers=admin
        ).status_code
        == 403
    )
    assert (
        client.put(f"{BASE}/settings", json={"institution_name": "New Name"}, headers=owner).json()[
            "institution_name"
        ]
        == "New Name"
    )
    cleared = client.put(f"{BASE}/settings", json={"escalation_email": ""}, headers=owner).json()
    assert cleared["escalation_email"] is None


@pytest.mark.parametrize(
    "payload",
    [{"escalation_email": "nope"}, {"languages": ["fr"]}, {"languages": []},
     {"allowed_origins": ["javascript:alert(1)"]}, {"allowed_origins": ["https://x.com/path"]},
     {"allowed_origins": ["https://u:p@x.com"]}, {"bot_name": ""}, {"welcome_message": "x" * 301}],
)  # fmt: skip
def test_settings_validation(client, users, payload):
    assert (
        client.put(
            f"{BASE}/settings", json=payload, headers=bearer(client, "owner@demo.test")
        ).status_code
        == 422
    )


def test_settings_change_is_visible_to_visitors(client, users):
    owner = bearer(client, "owner@demo.test")
    client.put(f"{BASE}/settings", json={"bot_name": "Helper Bot"}, headers=owner)
    key = client.get(f"{BASE}/settings", headers=owner).json()["site_key"]
    assert client.get(f"/api/v1/public/{key}/config").json()["bot_name"] == "Helper Bot"


# ------------------------------------------------------------------ password rules
@pytest.mark.parametrize("pw", ["short", "aaaaaaaaaaaa", "x" * 80, "user@demo.test"])
def test_password_rules(settings, pw):
    with pytest.raises(accounts.AccountError):
        accounts.validate_password(pw, "user@demo.test", settings)


def test_password_hashes_are_not_exposed(client, users):
    owner = bearer(client, "owner@demo.test")
    assert "password" not in client.get(f"{BASE}/users", headers=owner).text
