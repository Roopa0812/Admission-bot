import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.dashboard import DIST, is_asset_path, mount_dashboard


@pytest.fixture()
def dist(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Dash</title>")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    return tmp_path


def test_serves_index_with_security_headers(dist):
    app = FastAPI()
    assert mount_dashboard(app, dist) is True
    r = TestClient(app).get("/dashboard/")
    assert r.status_code == 200 and "Dash" in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-cache"


def test_assets_are_cached_and_slashless_url_redirects(dist):
    app = FastAPI()
    mount_dashboard(app, dist)
    client = TestClient(app)
    asset = client.get("/dashboard/assets/index-abc123.js")
    assert asset.status_code == 200
    assert "immutable" in asset.headers["cache-control"]
    assert client.get("/dashboard").status_code == 200  # redirected to /dashboard/


def test_no_directory_traversal(dist):
    (dist.parent / "secret.txt").write_text("top secret")
    app = FastAPI()
    mount_dashboard(app, dist)
    r = TestClient(app).get("/dashboard/..%2fsecret.txt")
    assert "top secret" not in r.text


def test_missing_build_is_not_an_error(tmp_path):
    app = FastAPI()
    assert mount_dashboard(app, tmp_path / "nope") is False
    assert TestClient(app).get("/dashboard/").status_code == 404


@pytest.mark.skipif(not (DIST / "index.html").exists(), reason="dashboard not built")
def test_real_build_is_compatible_with_the_csp():
    """The CSP forbids inline scripts; a build that needs one would show a blank page."""
    html = (DIST / "index.html").read_text()
    inline = [m for m in re.findall(r"<script\b([^>]*)>", html) if "src=" not in m]
    assert not inline
    assert "/dashboard/assets/" in html
    assert all(Path(DIST / p).exists() for p in re.findall(r'/dashboard/(assets/[^"]+)', html))


def test_main_app_serves_dashboard_when_built(client):
    if not (DIST / "index.html").exists():
        pytest.skip("dashboard not built")
    assert client.get("/dashboard/").status_code == 200
    assert client.get("/health").status_code == 200  # the API is unaffected


def test_asset_detection_works_for_windows_and_unix_paths():
    assert is_asset_path("assets/index-abc.js")
    assert is_asset_path("assets\\index-abc.js")  # what Starlette passes on Windows
    assert not is_asset_path("index.html")
    assert not is_asset_path("assets-backup/index.html")
