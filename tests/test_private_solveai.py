import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.free_demo import validate_trial
from gateway.main import app


@pytest.fixture
def private(tmp_path, monkeypatch):
    settings = {
        "IR_SOLVEAI_TRIAL": "one-gpt-oss-under-1-cent",
        "CONSOLE_TRIAL_LIMIT": "1",
        "QUBRID_PROJECT_ID": "a" * 32,
        "QUBRID_API_KEY": "fake-private-key",
        "DATABASE_URL": "sqlite:///" + str(tmp_path / "trial.db"),
        "ADMIN_KEY": "a" * 40,
    }
    monkeypatch.delenv("QUBRID_NO_PAID_BALANCE", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    for k, v in settings.items():
        monkeypatch.setenv(k, v)
    return settings


def test_private_config(private):
    validate_trial(private)
    for k, v in [
        ("CONSOLE_TRIAL_LIMIT", "2"),
        ("QUBRID_PROJECT_ID", "short"),
        ("QUBRID_API_KEY", " "),
        ("QUBRID_NO_PAID_BALANCE", "confirmed"),
        ("IR_SOLVEAI_TRIAL", "1"),
        ("ROUTER_MODE", "custom"),
    ]:
        with pytest.raises(ValueError):
            validate_trial({**private, k: v})


@pytest.mark.parametrize("status", [200, 503])
def test_private_once(private, monkeypatch, status):
    calls = []

    async def upstream(self, request, **kwargs):
        import json

        assert request.url.host == "api.qubrid.com"
        payload = json.loads(request.content)
        assert payload["model"] == "openai/gpt-oss-120b"
        assert payload["max_tokens"] == 512
        calls.append(payload)
        return httpx.Response(
            status,
            request=request,
            json={
                "choices": [
                    {"message": {"content": "Inertia."}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", upstream)
    path = "/v1/qubrid/gpt-oss/chat/completions"
    body = {
        "model": "default-chat",
        "messages": [{"role": "user", "content": "Explain inertia."}],
        "max_tokens": 512,
    }
    with TestClient(app):
        project = app.state.db.create("SolveAI Cloud", 100000, 60, "primary")
        other = app.state.db.create("Other", 100000, 60, "primary")
    monkeypatch.setenv("QUBRID_PROJECT_ID", project["id"])
    headers = {"Authorization": "Bearer " + project["key"]}
    with TestClient(app) as c:
        c.headers.update(headers)
        assert c.post("/demo/run/fallback").status_code == 200
        assert c.post("/v1/chat/completions", json=body).json()["model"] == "simulator"
        assert (
            c.post(
                path, json=body, headers={"Authorization": "Bearer " + other["key"]}
            ).status_code
            == 403
        )
        assert c.post(path.replace("gpt-oss", "adaptive"), json=body).status_code == 403
        for change in [
            {"max_tokens": 513},
            {"stream": True},
            {"messages": [{"role": "user", "content": "x" * 1025}]},
        ]:
            assert c.post(path, json={**body, **change}).status_code == 403
        admin = {
            "Authorization": "Bearer " + private["ADMIN_KEY"],
            "X-Project-Key": project["key"],
        }
        assert (
            c.post(
                "/admin/projects/" + project["id"] + "/trial", headers=admin, json=body
            ).status_code
            == 403
        )
        assert calls == []
        result = c.post(path, json=body)
        assert (result.status_code == 200) == (status == 200)
        if status == 200:
            assert result.json()["usage"]["total_tokens"] == 12
            assert app.state.db.history(project["id"])[0]["charge"] == 12
    with TestClient(app) as c:
        assert c.post(path, json=body, headers=headers).status_code == 429
        assert len(calls) == 1
