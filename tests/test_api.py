import pytest
from fastapi.testclient import TestClient

from gateway.main import app

ADMIN = {"Authorization": "Bearer test-admin-123456789012345"}


def make(c, budget=1000000, rpm=60):
    return c.post(
        "/admin/projects",
        headers=ADMIN,
        json={"name": "test", "budget": budget, "rpm": rpm},
    ).json()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_KEY", ADMIN["Authorization"][7:])
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "api.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    for name in ("PRIMARY_URL", "SECONDARY_URL"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer " + make(c)["key"]
        yield c


def send(c, text="hello", stream=False):
    return c.post(
        "/v1/chat/completions",
        json={
            "model": "default-chat",
            "messages": [{"role": "user", "content": text}],
            "stream": stream,
        },
    )


def test_route(client):
    assert send(client).json()["choices"][0]["message"]["content"].endswith("hello")
    assert send(client, "/fail").headers["x-provider"] == "secondary"
    assert send(client, "/invalid").status_code == 400
    assert send(client, "/outage").status_code == 503


def test_stream(client):
    assert "[DONE]" in send(client, "hello", True).text
    partial = send(client, "/interrupt", True)
    assert "interrupted" in partial.text and "[DONE]" not in partial.text
    assert partial.headers["x-provider"] == "primary"


def test_validation(client):
    assert send(client, "").status_code == 422


def test_keys(client):
    assert client.get("/admin/projects").status_code == 401
    info = make(client, rpm=1)
    client.headers["Authorization"] = "Bearer " + info["key"]
    assert send(client).status_code == 200
    assert send(client).status_code == 429
    resp = client.post("/admin/projects/" + info["id"] + "/key", headers=ADMIN)
    assert resp.status_code == 200
    assert send(client).status_code == 401
    client.headers["Authorization"] = "Bearer " + make(client, budget=1)["key"]
    assert send(client).status_code == 402
    assert send(client).status_code == 402


def test_outage(client):
    for _ in range(3):
        assert send(client, "/fail").status_code == 200
    assert send(client).headers["x-provider"] == "secondary"
    assert client.get("/metrics").status_code == 401
    assert "ir_fallbacks_total 4" in client.get("/metrics", headers=ADMIN).text
    pid = client.get("/admin/projects", headers=ADMIN).json()[0]["id"]
    history = client.get("/admin/projects/" + pid + "/requests", headers=ADMIN).json()
    assert history[0]["route"] == "primary:open > secondary"
    assert "/fail" not in str(history)


def test_project_isolation_and_accounting(client):
    first = make(client)
    second = make(client)
    client.headers["Authorization"] = "Bearer " + first["key"]
    res = send(client, "hello")
    usage = res.json()["usage"]
    expected = usage["prompt_tokens"] + 3 * usage["completion_tokens"]
    assert send(client, "/outage").status_code == 503
    projects = {p["id"]: p for p in client.get("/admin/projects", headers=ADMIN).json()}
    assert projects[first["id"]]["used"] == expected
    assert projects[second["id"]]["used"] == 0
    assert (
        client.get(
            "/admin/projects/" + second["id"] + "/requests", headers=ADMIN
        ).json()
        == []
    )
    assert (
        client.post(
            "/admin/projects/" + first["id"] + "/key?revoke=true", headers=ADMIN
        ).json()["key"]
        is None
    )
    assert send(client).status_code == 401


def test_stream_charge_and_privacy(client):
    pid = client.get("/admin/projects", headers=ADMIN).json()[0]["id"]
    assert send(client, "private text", True).status_code == 200
    log = client.get("/admin/projects/" + pid + "/requests", headers=ADMIN).json()[0]
    assert log["outcome"] == "ok" and log["tokens"] > 0 and log["charge"] > 0
    assert "private text" not in str(log)


def test_console_contract(client):
    assert client.get("/admin/status", headers=ADMIN).json() == {"mode": "Simulation"}
    assert client.get("/").status_code == 200
    assert client.get("/style.css").status_code == 200
    assert client.get("/admin/status").status_code == 401


def test_adaptive_console(client):
    project = client.get("/admin/projects", headers=ADMIN).json()[0]
    path = "/admin/projects/" + project["id"] + "/routing"
    assert client.post(path, json={"preferred": "adaptive"}).status_code == 401
    assert (
        client.post(path, headers=ADMIN, json={"preferred": "unknown"}).status_code
        == 422
    )
    assert client.post(path, headers=ADMIN, json={"preferred": "adaptive"}).is_success
    assert client.get("/admin/routing").status_code == 401
    first = send(client, "/fail", True)
    assert first.headers["x-provider"] == "secondary"
    rank = client.get("/admin/routing", headers=ADMIN).json()
    assert rank[0]["name"] == "secondary" and rank[1]["failures"] == 1
    assert send(client, "hello", True).headers["x-provider"] == "secondary"
    assert send(client).headers["x-provider"] == "primary"
    assert client.post(path, headers=ADMIN, json={"preferred": "primary"}).is_success
    assert send(client, "hello", True).headers["x-provider"] == "primary"


def test_adaptive_partial_stream(client):
    new = client.post(
        "/admin/projects",
        headers=ADMIN,
        json={"name": "adaptive", "budget": 100000, "preferred": "adaptive"},
    ).json()
    client.headers["Authorization"] = "Bearer " + new["key"]
    response = send(client, "/interrupt", True)
    assert "interrupted" in response.text
    assert app.state.db.history(new["id"])[0]["route"] == "primary"
    assert send(client, "next", True).headers["x-provider"] == "secondary"
