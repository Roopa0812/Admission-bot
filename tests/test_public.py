from app.core.security import new_site_key
from app.db.models import Tenant


def test_widget_config_returns_defaults(client, db_session):
    key = new_site_key()
    db_session.add(Tenant(slug="x", name="X University", site_key=key, settings={}))
    db_session.commit()

    r = client.get(f"/api/v1/public/{key}/config")
    assert r.status_code == 200
    body = r.json()
    assert body["institution_name"] == "X University"
    assert body["bot_name"] == "Admission Assistant"
    assert body["languages"] == ["en"]


def test_widget_config_uses_tenant_settings(client, db_session):
    key = new_site_key()
    db_session.add(
        Tenant(
            slug="y",
            name="Y School",
            site_key=key,
            settings={"bot_name": "Y Bot", "languages": ["en", "ta"]},
        )
    )
    db_session.commit()
    body = client.get(f"/api/v1/public/{key}/config").json()
    assert body["bot_name"] == "Y Bot"
    assert body["languages"] == ["en", "ta"]


def test_unknown_site_key_404(client):
    assert client.get("/api/v1/public/pk_nope/config").status_code == 404


def test_inactive_tenant_404(client, db_session):
    key = new_site_key()
    db_session.add(Tenant(slug="z", name="Z", site_key=key, is_active=False, settings={}))
    db_session.commit()
    assert client.get(f"/api/v1/public/{key}/config").status_code == 404
