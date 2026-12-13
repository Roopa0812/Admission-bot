from app.llm.factory import get_llm
from tests.conftest import FakeLLM


def test_liveness(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_readiness_ok(client):
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "database": True, "llm": True}


def test_readiness_degraded_when_llm_down(client):
    client.app.dependency_overrides[get_llm] = lambda: FakeLLM(healthy=False)
    body = client.get("/health/ready").json()
    assert body["status"] == "degraded"
    assert body["llm"] is False
