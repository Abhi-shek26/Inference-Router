"""Exercise the stack verifier against the gateway without a Docker daemon."""

import io
import json
import urllib.error
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

import stack
from gateway.main import app


def test_verifier_waits_for_new_scrape(monkeypatch, tmp_path):
    env = {name: "test-only-long-credential-" + name for name in stack.NAMES}
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "lab.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    samples = iter([1, 2])
    observed = []
    with TestClient(app) as client:
        client.app.state.metrics.fallbacks = 1

        def respond(req, timeout):
            url = urlsplit(req.full_url)
            if url.port == 3300:
                if url.path == "/api/dashboards/uid/ir-ops":
                    return io.BytesIO(b'{"dashboard":{"uid":"ir-ops"}}')
                if url.path.endswith("/api/v1/rules"):
                    rules = [
                        {"name": n}
                        for n in (
                            "RouterUnreachable",
                            "RouterDependencyDown",
                            "RouterHighFailureRate",
                        )
                    ]
                    return io.BytesIO(
                        json.dumps({"data": {"groups": [{"rules": rules}]}}).encode()
                    )
                assert url.query == "query=ir_fallbacks_total"
                value = next(samples)
                observed.append(value)
                result = {"data": {"result": [{"value": [0, str(value)]}]}}
                return io.BytesIO(json.dumps(result).encode())
            assert url.port == 8100
            res = client.request(
                req.get_method(),
                url.path + ("?" + url.query if url.query else ""),
                headers=req.headers,
                content=req.data,
            )
            if res.is_error:
                raise urllib.error.HTTPError(
                    req.full_url, res.status_code, "", {}, None
                )
            return io.BytesIO(res.content)

        monkeypatch.setattr(stack.urllib.request, "urlopen", respond)
        monkeypatch.setattr(stack, "time", type("Clock", (), {"sleep": lambda _: None}))
        stack.verify(env)
        assert observed == [1, 2]


def test_verifier_stops_before_live_traffic(monkeypatch):
    replies = iter([{"status": "ok"}, {"status": "ready"}, {"mode": "Live providers"}])
    monkeypatch.setattr(stack, "fetch", lambda *args: next(replies))
    with pytest.raises(RuntimeError, match="Refusing live inference"):
        stack.verify({"ADMIN_KEY": "test-only"})
