from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient

from gateway.main import app

ADMIN = {"Authorization": "Bearer operator-for-console-tests"}
BODY = {
    "model": "default-chat",
    "messages": [{"role": "user", "content": "hello"}],
    "stream": True,
}


def test_console_trial(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_KEY", "operator-for-console-tests")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "lab.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "0")
    with TestClient(app) as client:
        assert (
            client.post("/admin/projects/p/trial", headers=ADMIN, json=BODY).status_code
            == 403
        )

    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "1")
    monkeypatch.setenv("QUBRID_NO_PAID_BALANCE", "confirmed")
    monkeypatch.setenv("QUBRID_API_KEY", "test-only")
    calls = []

    async def send(self, request, **kwargs):
        calls.append(request.url.host)
        return httpx.Response(
            200,
            request=request,
            text=(
                'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":1}}\n\n'
                "data: [DONE]\n\n"
            ),
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(app) as client:
        project = app.state.db.create("console", 100000, 60, "primary")
        path = "/admin/projects/" + project["id"] + "/trial"
        headers = {**ADMIN, "X-Project-Key": project["key"]}
        assert client.post(path, headers=ADMIN, json=BODY).status_code == 401
        assert (
            client.post(
                path, headers={"X-Project-Key": project["key"]}, json=BODY
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/admin/projects/other/trial", headers=headers, json=BODY
            ).status_code
            == 403
        )
        assert not calls
        with ThreadPoolExecutor(4) as pool:
            responses = list(
                pool.map(
                    lambda _: client.post(path, headers=headers, json=BODY), range(4)
                )
            )
        assert sorted(r.status_code for r in responses) == [200, 429, 429, 429]
        assert "[DONE]" in next(r.text for r in responses if r.is_success)
        assert app.state.db.history(project["id"])[0]["tokens"] == 8
        metrics = client.get("/metrics", headers=ADMIN).text
        assert (
            "ir_qubrid_tokens_total 8" in metrics
            and "ir_qubrid_requests_total 1" in metrics
        )
    with TestClient(app) as client:
        assert client.get("/admin/status", headers=ADMIN).json()["trial"]["used"] == 1
        assert client.post(path, headers=headers, json=BODY).status_code == 429
        sim = client.post(
            "/v1/chat/completions",
            headers={"Authorization": "Bearer " + project["key"]},
            json=BODY,
        )
        assert sim.headers["X-Provider"] == "primary"
        assert calls == ["api.qubrid.com"]
