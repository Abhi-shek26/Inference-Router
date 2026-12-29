import pytest
from fastapi.testclient import TestClient

from gateway.main import app


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_KEY", "demo-tests-only-operator-key")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "test.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    with TestClient(app) as api:
        yield api


def test_public_demo_is_isolated(client, monkeypatch):
    monkeypatch.setenv("ROUTER_MODE", "custom")
    assert "Run simulation" in client.get("/demo").text
    assert client.post("/demo/run/live").status_code == 422
    for scenario, expected in [
        ("normal", [("primary", 200)]),
        ("fallback", [("primary", 503), ("secondary", 200)]),
        ("cost", [("secondary", 200)]),
        ("complexity", [("primary", 200)]),
    ]:
        r = client.post("/demo/run/" + scenario, json={"prompt": "ignore this"})
        data = r.json()
        assert data["id"] == r.headers["x-request-id"]
        assert [(s["name"], s["status"]) for s in data["steps"]] == expected
        assert data["tokens"] > 0 and data["ms"] > 0
        assert "ignore this" not in data["reply"]
    assert not app.state.metrics.counts
    assert not app.state.routing.samples
    assert not app.state.db.overview()


def test_operator_monitor(client):
    assert client.get("/admin/monitor").status_code == 401
    auth = {"Authorization": "Bearer demo-tests-only-operator-key"}
    url = "/admin/monitor"
    assert client.get(url, headers=auth).json()["mean_ms"] is None
    app.state.metrics.record("ok", 0.05, True)
    response = client.get(url, headers=auth)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "checks": {"database": True},
        "requests": 1,
        "mean_ms": 50,
        "outcomes": {"ok": 1},
        "fallbacks": 1,
        "circuits": {"primary": "closed", "secondary": "closed"},
    }
