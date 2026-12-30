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


def test_guest_uses_only_simulated_providers(client, monkeypatch):
    import httpx

    async def never_call_upstream(*args, **kwargs):
        pytest.fail("Unexpected live request")

    monkeypatch.setattr(httpx.AsyncClient, "send", never_call_upstream)
    monkeypatch.setenv("ROUTER_MODE", "custom")
    db = app.state.db
    private = db.create("Private account", 100000, 20, "primary")
    before = db.overview()
    assert client.get("/guest").status_code == 200
    for prompt, policy, expected in [
        ("hi", "primary", [("primary", 200)]),
        ("hello", "secondary", [("secondary", 200)]),
        ("/fail hi", "primary", [("primary", 503), ("secondary", 200)]),
        ("hi", "cost", [("secondary", 200)]),
        ("hello", "complexity", [("secondary", 200)]),
        ("Design a queue", "complexity", [("primary", 200)]),
        ("/outage", "primary", [("primary", 503), ("secondary", 503)]),
        ("/invalid", "primary", [("primary", 400)]),
    ]:
        response = client.post("/guest/run", json={"prompt": prompt, "policy": policy})
        assert response.status_code == 200
        data = response.json()
        assert "set-cookie" not in response.headers
        assert response.headers["x-request-id"] == data["id"]
        assert [(s["name"], s["status"]) for s in data["steps"]] == expected
        assert (
            private["key"] not in response.text
            and "Private account" not in response.text
        )
        if expected[-1][1] == 200:
            assert data["reply"] == "Simulated response: " + prompt
            assert data["tokens"] == len(prompt) + len(data["reply"])
            special = (
                policy in ("cost", "complexity") and expected[-1][0] == "secondary"
            )
            assert data["charge"] == (
                2 * len(prompt) + len(data["reply"])
                if special
                else len(prompt) + 3 * len(data["reply"])
            )
        else:
            assert data["tokens"] == data["charge"] == 0
    assert db.overview() == before
    assert db.history(private["id"]) == []
    assert db.trial_count() == 0
    assert not app.state.metrics.counts and not app.state.routing.samples
    for path in ("/admin/projects", "/admin/monitor", "/admin/status"):
        assert client.get(path).status_code == 401
    assert (
        client.post(
            "/admin/projects", json={"name": "blocked", "budget": 1}
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"prompt": " "},
        {"prompt": "x" * 501},
        {"prompt": "hi", "policy": "qubrid"},
        {"prompt": "hi", "model": "gpt-oss"},
        {"prompt": "hi", "project_id": "private"},
    ],
)
def test_guest_rejects_unsupported_input(client, payload):
    assert client.post("/guest/run", json=payload).status_code == 422
    assert not app.state.db.overview()
