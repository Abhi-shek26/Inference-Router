import json

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.main import app

GPT = "openai/gpt-oss-120b"
NEM = "nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-BF16"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "operator-model-test-only")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "lab.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "5")
    monkeypatch.setenv("QUBRID_NO_PAID_BALANCE", "confirmed")
    monkeypatch.setenv("QUBRID_API_KEY", "test-only")
    calls = []
    responses = []

    async def upstream(self, request, **kwargs):
        assert request.url.host == "api.qubrid.com"
        assert request.headers["Authorization"] == "Bearer test-only"
        payload = json.loads(request.content)
        calls.append(payload["model"])
        if calls[-1] == NEM:
            assert payload.get("reasoning_effort") == "none"
        else:
            assert "reasoning_effort" not in payload
        status = responses.pop(0) if responses else 200
        if status in ("length", "stop"):
            return httpx.Response(
                200,
                request=request,
                text=(
                    'data: {"choices":[{"delta":{"content":null,"reasoning_content":"test"}}]}\n\n'
                    'data: {"choices":[{"delta":{"content":" "},"finish_reason":"'
                    + status
                    + '"}]}\n\n'
                    'data: {"choices":[],"usage":{"prompt_tokens":37,"completion_tokens":512}}\n\n'
                    "data: [DONE]\n\n"
                ),
            )
        text = 'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        if status != "partial":
            text += 'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":1}}\n\ndata: [DONE]\n\n'
        return httpx.Response(
            200 if status == "partial" else status, request=request, text=text
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", upstream)
    with TestClient(app) as client:
        p = app.state.db.create("Trial", 10000, 60, "primary")
        client.headers.update(
            {
                "Authorization": "Bearer operator-model-test-only",
                "X-Project-Key": p["key"],
            }
        )

        def send(name="adaptive"):
            return client.post(
                "/admin/projects/" + p["id"] + "/trial",
                params={"model": name},
                json={
                    "model": "default-chat",
                    "messages": [{"role": "user", "content": "hi"}],
                    "stream": True,
                },
            )

        yield send, calls, responses, client, p["id"]


def test_pin_and_validate(lab):
    send, calls, responses, _, _ = lab
    assert send("arbitrary").status_code == 422
    assert send("nemotron").headers["x-provider"] == "nemotron"
    responses.append(503)
    assert send("gpt-oss").status_code == 503
    assert calls == [NEM, GPT]


@pytest.mark.parametrize(
    "reason,outcome", [("length", "empty_limit"), ("stop", "empty")]
)
def test_no_visible_answer(lab, reason, outcome):
    send, calls, responses, client, pid = lab
    responses.append(reason)
    reply = send("nemotron")
    assert outcome in reply.text and "[DONE]" not in reply.text
    row = app.state.db.history(pid)[0]
    assert row["outcome"] == outcome and row["tokens"] == 549
    assert calls == [NEM] and app.state.db.trial_count() == 1
    ranks = client.get("/admin/routing?trial=true").json()
    assert next(row for row in ranks if row["name"] == "nemotron")["failures"] == 1


def test_fallback_and_learning(lab):
    send, calls, responses, client, pid = lab
    responses.append(503)
    assert "[DONE]" in send().text
    assert app.state.db.history(pid)[0]["route"] == "gpt-oss:503 > nemotron"
    assert client.get("/admin/routing?trial=true").json()[0]["name"] == "nemotron"
    assert send().headers["x-provider"] == "nemotron"
    assert calls == [GPT, NEM, NEM]
    assert app.state.db.trial_count() == 3
    metrics = client.get("/metrics").text
    assert 'ir_qubrid_model_attempts_total{model="gpt-oss"} 1' in metrics
    assert 'ir_qubrid_model_tokens_total{model="nemotron"} 20' in metrics


def test_no_extra_call_at_limit(lab):
    send, calls, responses, _, _ = lab
    app.state.trial_limit = 1
    responses.append(503)
    assert send().status_code == 429
    assert calls == [GPT] and app.state.db.trial_count() == 1


@pytest.mark.parametrize("status", [402, 429, 401, "partial"])
def test_shared_errors_and_partial_output(lab, status):
    send, calls, responses, _, _ = lab
    responses.append(status)
    result = send()
    if status == "partial":
        assert "interrupted" in result.text and "[DONE]" not in result.text
    else:
        assert result.status_code == (502 if status == 401 else status)
    if status == 402:
        assert send("nemotron").status_code == 402
    assert calls == [GPT]


def test_project_qubrid_opt_in(lab, monkeypatch):
    _, calls, _, c, pid = lab
    key = c.headers["X-Project-Key"]
    headers = {"Authorization": "Bearer " + key}
    path = "/v1/chat/completions"
    alias = "/v1/qubrid/adaptive/chat/completions"
    body = {
        "model": "default-chat",
        "messages": [{"role": "user", "content": "Explain gravity"}],
    }
    assert c.post(alias, json=body, headers=headers).status_code == 403
    monkeypatch.setattr(app.state, "live_project", pid)
    assert c.post(path, json=body, headers=headers).headers["x-provider"] == "primary"
    other = app.state.db.create("other", 10000, 60, "primary")
    assert (
        c.post(
            alias, json=body, headers={"Authorization": "Bearer " + other["key"]}
        ).status_code
        == 403
    )
    assert (
        c.post(
            alias, json=body, headers={"Authorization": "Bearer invalid"}
        ).status_code
        == 401
    )
    assert (
        c.post(
            path, json=body, headers={**headers, "X-Qubrid-Route": "unknown"}
        ).status_code
        == 422
    )
    assert c.get("/admin/trial-usage", headers=headers).status_code == 401
    assert not calls and app.state.db.trial_count() == 0

    replies = [503, 200, 200, 200]

    async def upstream(self, request, **kwargs):
        data = json.loads(request.content)
        assert data["stream"] is False
        assert request.url.host == "api.qubrid.com"
        assert request.headers["authorization"] == "Bearer test-only"
        calls.append(data["model"])
        status = replies.pop(0)
        return httpx.Response(
            status,
            request=request,
            json={
                "model": data["model"],
                "choices": [
                    {
                        "message": {"content": "Gravity attracts masses."},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 9, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", upstream)
    result = c.post(alias, json=body, headers=headers)
    assert result.headers["x-provider"] == "nemotron"
    assert result.json()["usage"]["total_tokens"] == 12
    row = app.state.db.history(pid)[0]
    assert (
        row["id"] == result.headers["x-request-id"]
        and row["route"] == "gpt-oss:503 > nemotron"
    )
    assert row["tokens"] == 12 and row["outcome"] == "ok"
    assert (
        c.post(
            path, json=body, headers={**headers, "X-Qubrid-Route": "adaptive"}
        ).headers["x-provider"]
        == "nemotron"
    )
    assert (
        c.post(
            path, json=body, headers={**headers, "X-Qubrid-Route": "gpt-oss"}
        ).headers["x-provider"]
        == "gpt-oss"
    )
    assert calls == [GPT, NEM, NEM, GPT]
    assert c.get("/admin/trial-usage").json() == {"used": 4}
    monkeypatch.setattr(app.state, "trial_limit", 4)
    assert c.post(alias, json=body, headers=headers).status_code == 429
    assert len(calls) == 4


@pytest.mark.parametrize(
    "answer,reason,outcome",
    [
        (" ", "length", "empty_limit"),
        ("", "stop", "empty"),
        ("half", "length", "truncated"),
    ],
)
def test_incomplete_project_answer(lab, monkeypatch, answer, reason, outcome):
    _, calls, _, c, pid = lab
    monkeypatch.setattr(app.state, "live_project", pid)

    async def upstream(self, request, **kwargs):
        calls.append(request.url.host)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": answer}, "finish_reason": reason}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", upstream)
    reply = c.post(
        "/v1/qubrid/adaptive/chat/completions",
        json={
            "model": "default-chat",
            "messages": [{"role": "user", "content": "test"}],
        },
        headers={"Authorization": "Bearer " + c.headers["X-Project-Key"]},
    )
    assert reply.status_code == 502 and calls == ["api.qubrid.com"]
    row = app.state.db.history(pid)[0]
    assert row["outcome"] == outcome and row["tokens"] == 12
