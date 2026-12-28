import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.main import app
from gateway.providers import configured


def test_default_cannot_accidentally_go_live(monkeypatch):
    monkeypatch.delenv("ROUTER_MODE", raising=False)
    monkeypatch.setenv("PRIMARY_URL", "https://example.test")
    assert all(p.url.startswith("mock://") for p in configured())
    monkeypatch.setenv("ROUTER_MODE", "qubrid")
    monkeypatch.delenv("QUBRID_NO_PAID_BALANCE", raising=False)
    with pytest.raises(ValueError):
        configured()


def test_qubrid_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("ROUTER_MODE", "qubrid")
    monkeypatch.setenv("QUBRID_NO_PAID_BALANCE", "confirmed")
    monkeypatch.setenv("QUBRID_API_KEY", "placeholder")
    monkeypatch.setenv("ADMIN_KEY", "test-only-operator-access")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "gateway.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    attempts = []

    def respond(req):
        attempts.append(req)
        assert str(req.url) == "https://api.qubrid.com/api/v1/chat/completions"
        assert req.headers["authorization"] == "Bearer placeholder"
        assert b"openai/gpt-oss-120b" in req.content
        if len(attempts) > 1:
            return httpx.Response(402)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 1},
            },
        )

    with TestClient(app) as c:

        async def replace():
            app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))

        c.portal.call(replace)
        try:
            key = app.state.db.create("test", 1000, 60, "primary")["key"]
            c.headers["Authorization"] = "Bearer " + key
            data = {
                "model": "default-chat",
                "messages": [{"role": "user", "content": "hey"}],
            }

            def send():
                return c.post("/v1/chat/completions", json=data)

            data["max_tokens"] = 3000
            assert send().status_code == 422 and not attempts
            data["max_tokens"] = 100
            assert send().status_code == 200
            assert send().status_code == 402
            assert send().status_code == 402
            assert len(attempts) == 2
            assert app.state.db.overview()[0]["used"] == 0
        finally:
            c.portal.call(app.state.client.aclose)
