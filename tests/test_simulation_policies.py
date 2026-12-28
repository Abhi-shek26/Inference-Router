import json

import pytest
from fastapi.testclient import TestClient

from gateway.main import app
from gateway.providers import configured

ADMIN = {"Authorization": "Bearer test-operator-credential"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "policies.db"))
    monkeypatch.setenv("ADMIN_KEY", "test-operator-credential")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "0")
    with TestClient(app) as c:
        yield c


def create(client, policy, budget=100000):
    result = (
        client.post(
            "/admin/projects",
            headers=ADMIN,
            json={"name": "example", "preferred": policy, "budget": budget},
        )
        .raise_for_status()
        .json()
    )
    client.headers["Authorization"] = "Bearer " + result["key"]
    return result["id"]


def send(client, prompt, cap=512, stream=False):
    return client.post(
        "/v1/chat/completions",
        json={
            "model": "default-chat",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": cap,
            "stream": stream,
        },
    )


def test_cost_accounting(client):
    pid = create(client, "cost")
    response = send(client, "hello")
    decision = json.loads(response.headers["x-routing-decision"])
    assert decision["costs"] == {"primary": 1541, "secondary": 522}
    assert decision["served"] == "secondary"
    assert "hello" not in str(decision)
    assert (
        app.state.db.history(pid)[0]["charge"]
        == 10 + response.json()["usage"]["completion_tokens"]
    )
    assert send(client, "x" * 100, 32).headers["x-provider"] == "primary"
    assert send(client, "x" * 64, 32).headers["x-provider"] == "primary"


@pytest.mark.parametrize(
    "prompt,first,served",
    [
        ("What is recursion?", "secondary", "secondary"),
        ("Debug this function", "primary", "primary"),
        ("What is TCP? How is it different from UDP?", "primary", "primary"),
        ("word " * 120, "primary", "primary"),
        ("/fail Design an API", "primary", "secondary"),
    ],
)
def test_complexity_stream(client, prompt, first, served):
    create(client, "complexity")
    response = send(client, prompt, stream=True)
    assert "[DONE]" in response.text
    decision = json.loads(response.headers["x-routing-decision"])
    assert decision["first"] == first
    assert decision["served"] == response.headers["x-provider"] == served


def test_budget_and_switch(client):
    pid = create(client, "primary", budget=600)
    path = "/admin/projects/" + pid + "/routing"
    assert client.post(path, headers=ADMIN, json={"preferred": "cost"}).is_success
    assert send(client, "hello").status_code == 402
    assert not app.state.db.history(pid)
    assert send(client, "hello", cap=100).is_success


def test_simulation_only(client, monkeypatch):
    pid = create(client, "complexity")
    monkeypatch.setenv("QUBRID_API_KEY", "dummy")
    monkeypatch.setenv("QUBRID_NO_PAID_BALANCE", "confirmed")
    monkeypatch.setattr(app.state, "providers", configured("qubrid"))
    assert (
        client.post(
            "/admin/projects/" + pid + "/routing",
            headers=ADMIN,
            json={"preferred": "cost"},
        ).status_code
        == 422
    )
    assert send(client, "hello").status_code == 409
