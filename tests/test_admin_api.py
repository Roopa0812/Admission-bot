import pytest

H = {"X-Admin-Key": "test-admin-key"}


@pytest.fixture()
def tenant(make_tenant):
    return make_tenant("demo")


def upload(
    client, name="fees.md", data=b"# Fees\n\nCSE tuition is 1,10,000.", slug="demo", headers=H
):
    return client.post(
        f"/api/v1/admin/{slug}/sources/upload", files={"file": (name, data)}, headers=headers
    )


def test_requires_admin_key(client, tenant):
    assert client.get("/api/v1/admin/demo/sources").status_code == 401
    assert (
        client.get("/api/v1/admin/demo/sources", headers={"X-Admin-Key": "wrong"}).status_code
        == 401
    )
    assert client.get("/api/v1/admin/demo/sources", headers=H).status_code == 200


def test_unknown_tenant_404(client):
    assert client.get("/api/v1/admin/nope/sources", headers=H).status_code == 404


def test_upload_processes_in_background_and_becomes_ready(client, tenant):
    r = upload(client)
    assert r.status_code == 202
    assert r.json()["status"] == "pending"

    listing = client.get("/api/v1/admin/demo/sources", headers=H).json()
    assert len(listing) == 1
    assert listing[0]["status"] == "ready"
    assert listing[0]["chunk_count"] >= 1
    assert listing[0]["name"] == "fees.md"


def test_search_endpoint_returns_cited_hits(client, tenant):
    upload(client, "fees.md", b"# Fees\n\n## Hostel\n\nDouble sharing room costs 1,05,000.")
    upload(client, "dates.md", b"# Dates\n\nEntrance test on 16 May 2027.")
    r = client.post(
        "/api/v1/admin/demo/search", json={"query": "hostel double room cost", "k": 2}, headers=H
    )
    assert r.status_code == 200
    top = r.json()[0]
    assert top["source_name"] == "fees.md"
    assert top["heading"] == "Fees > Hostel"
    assert "1,05,000" in top["content"]


def test_search_validates_input(client, tenant):
    r = client.post("/api/v1/admin/demo/search", json={"query": "x"}, headers=H)
    assert r.status_code == 422


def test_duplicate_upload_409(client, tenant):
    assert upload(client).status_code == 202
    assert upload(client, name="again.md").status_code == 409


def test_unsupported_type_415(client, tenant):
    assert upload(client, "tool.exe", b"MZ").status_code == 415


def test_failed_processing_is_visible_in_listing(client, tenant):
    upload(client, "broken.docx", b"PK not a real docx")
    item = client.get("/api/v1/admin/demo/sources", headers=H).json()[0]
    assert item["status"] == "failed"
    assert "valid .docx" in item["error"]


def test_delete_source(client, tenant):
    sid = upload(client).json()["id"]
    assert client.delete(f"/api/v1/admin/demo/sources/{sid}", headers=H).status_code == 204
    assert client.get("/api/v1/admin/demo/sources", headers=H).json() == []
    assert client.delete(f"/api/v1/admin/demo/sources/{sid}", headers=H).status_code == 404


def test_cannot_touch_another_tenants_source(client, tenant, make_tenant):
    make_tenant("other")
    sid = upload(client).json()["id"]
    # tenant "other" cannot delete or see demo's source
    assert client.delete(f"/api/v1/admin/other/sources/{sid}", headers=H).status_code == 404
    assert client.get("/api/v1/admin/other/sources", headers=H).json() == []
    assert (
        client.post(
            "/api/v1/admin/other/search", json={"query": "tuition fee cse"}, headers=H
        ).json()
        == []
    )


def test_ask_endpoint_returns_answer_and_citations(client, tenant):
    upload(client, "fees.md", b"# Fees\n\n## Hostel\n\nDouble sharing room costs 1,05,000.")
    r = client.post(
        "/api/v1/admin/demo/ask", json={"question": "hostel double sharing room cost"}, headers=H
    )
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "fake answer"
    assert body["escalate"] is False
    assert body["citations"][0]["source_name"] == "fees.md"


def test_ask_endpoint_escalates_when_nothing_relevant(client, tenant):
    upload(client, "fees.md", b"# Fees\n\nDouble sharing room costs 1,05,000.")
    body = client.post(
        "/api/v1/admin/demo/ask", json={"question": "quantum chromodynamics lattice"}, headers=H
    ).json()
    assert body["escalate"] is True and body["reason"] == "no_relevant_context"
    assert body["citations"] == []


def test_ask_requires_key_and_valid_input(client, tenant):
    assert (
        client.post("/api/v1/admin/demo/ask", json={"question": "hello there"}).status_code == 401
    )
    assert (
        client.post("/api/v1/admin/demo/ask", json={"question": "x"}, headers=H).status_code == 422
    )


@pytest.mark.parametrize("mode", ["hybrid", "vector", "keyword"])
def test_search_modes(client, tenant, mode):
    upload(client, "fees.md", b"# Fees\n\n## Hostel\n\nDouble sharing room costs 1,05,000.")
    r = client.post(
        "/api/v1/admin/demo/search", json={"query": "double sharing room", "mode": mode}, headers=H
    )
    assert r.status_code == 200
    assert r.json()[0]["source_name"] == "fees.md"
    if mode == "keyword":
        assert r.json()[0]["bm25"] > 0


def test_search_rejects_unknown_mode(client, tenant):
    r = client.post(
        "/api/v1/admin/demo/search", json={"query": "abc def", "mode": "magic"}, headers=H
    )
    assert r.status_code == 422
