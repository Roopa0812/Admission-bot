import re
from pathlib import Path

from app.api.routes import pages
from app.api.routes.public_chat import origin_allowed
from app.core.config import Settings
from app.db.models import Tenant

KEY = "pk_pagetestkey1234567"


def _tenant(session_factory, origins):
    with session_factory() as db:
        db.add(
            Tenant(
                name="Page College",
                slug="page-college",
                institution_type="college",
                site_key=KEY,
                allowed_domains=origins,
            )
        )
        db.commit()


def _ancestors(response) -> list[str]:
    csp = response.headers["content-security-policy"]
    return re.search(r"frame-ancestors ([^;]+)", csp).group(1).split()


def test_chat_page_allows_only_the_institutions_websites_to_embed_it(client, session_factory):
    _tenant(session_factory, ["https://www.college.edu", "http://localhost:3000"])
    r = client.get(f"/chat?key={KEY}")
    assert r.status_code == 200
    ancestors = _ancestors(r)
    assert "https://www.college.edu" in ancestors and "'self'" in ancestors
    assert "https://evil.example" not in ancestors
    assert "*" not in ancestors  # never a bare wildcard


def test_unknown_or_malformed_key_gets_no_third_party_embedding(client):
    for key in ("pk_doesnotexist12345", "not-a-key", "'; frame-ancestors *"):
        r = client.get("/chat", params={"key": key})
        assert r.status_code == 200
        outside = [a for a in _ancestors(r) if a != "'self'" and "localhost" not in a]
        assert not [a for a in outside if "127.0.0.1" not in a]  # only dev-mode localhost allowed
    assert _ancestors(client.get("/chat"))[0] == "'self'"


def test_production_mode_has_no_localhost_ancestors(client, settings, session_factory):
    from app.core.config import get_settings

    _tenant(session_factory, ["https://www.college.edu"])
    prod = settings.model_copy(update={"app_env": "prod", "secret_key": "x" * 40})
    client.app.dependency_overrides[get_settings] = lambda: prod
    ancestors = _ancestors(client.get(f"/chat?key={KEY}"))
    assert not any("localhost" in a or "127.0.0.1" in a for a in ancestors)
    assert "https://www.college.edu" in ancestors


def test_malicious_origins_in_settings_never_reach_the_header(client, session_factory):
    _tenant(session_factory, ["https://ok.edu", "https://x.edu; script-src *", "javascript:alert(1)"])
    csp = client.get(f"/chat?key={KEY}").headers["content-security-policy"]
    assert "https://ok.edu" in csp
    assert "script-src *" not in csp and "javascript:" not in csp


def test_chat_page_csp_forbids_inline_code(client):
    r = client.get("/chat")
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp
    assert "x-frame-options" not in r.headers  # it would contradict frame-ancestors
    inline = [m for m in re.findall(r"<script\b([^>]*)>", r.text) if "src=" not in m]
    assert not inline and " style=" not in r.text and "<style" not in r.text


def test_demo_address_still_works(client):
    assert client.get("/demo?key=whatever").status_code == 200


def test_widget_script_is_served_for_other_websites(client):
    r = client.get("/widget.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/javascript")
    assert "max-age" in r.headers["cache-control"]
    assert r.headers["cross-origin-resource-policy"] == "cross-origin"
    assert "data-key" in r.text and "/chat?key=" in r.text


def test_chat_assets_are_served(client):
    assert client.get("/chat-assets/chat.css").status_code == 200
    assert client.get("/chat-assets/chat.js").status_code == 200
    assert client.get("/chat-assets/../index.html").status_code in (400, 404)


def test_page_survives_a_database_outage(client):
    from sqlalchemy.exc import OperationalError

    from app.db.session import get_db

    def broken():
        raise OperationalError("select 1", {}, Exception("connection refused"))
        yield  # pragma: no cover

    client.app.dependency_overrides[get_db] = broken
    # the dependency itself fails: the global handler answers 503 JSON, never a hanging page
    assert client.get(f"/chat?key={KEY}").status_code == 503


def test_hosted_page_origin_is_accepted_by_the_api_only_when_configured():
    tenant = Tenant(name="T", slug="t", site_key=KEY, allowed_domains=["https://www.college.edu"])
    prod = Settings(app_env="prod", secret_key="x" * 40, public_base_url="https://bot.college.edu/")
    assert origin_allowed(tenant, "https://bot.college.edu", prod)  # the widget iframe's origin
    assert origin_allowed(tenant, "https://www.college.edu", prod)
    assert not origin_allowed(tenant, "https://evil.example", prod)
    unconfigured = Settings(app_env="prod", secret_key="x" * 40)
    assert not origin_allowed(tenant, "https://bot.college.edu", unconfigured)


def test_widget_and_chat_files_exist():
    assert pages.WIDGET_FILE.is_file() and (pages.CHAT_DIR / "index.html").is_file()
    assert Path(pages.CHAT_DIR / "assets" / "chat.js").is_file()
