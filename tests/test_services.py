"""Opt-in test for a dedicated, disposable PostgreSQL and Redis pair."""

import os

import pytest
from fastapi.testclient import TestClient

from gateway.main import app


@pytest.mark.skipif(
    not (os.getenv("TEST_DATABASE_URL") and os.getenv("TEST_REDIS_URL")),
    reason="Requires dedicated PostgreSQL and Redis",
)
def test_shared_services(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    monkeypatch.setenv("REDIS_URL", os.environ["TEST_REDIS_URL"])
    monkeypatch.setenv("ADMIN_KEY", "integration-test-only-operator")
    for name in ("PRIMARY_URL", "SECONDARY_URL"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(app) as c:
        data = (
            c.post(
                "/admin/projects",
                headers={"Authorization": "Bearer integration-test-only-operator"},
                json={"name": "Integration", "budget": 5000, "rpm": 1},
            )
            .raise_for_status()
            .json()
        )
        c.headers["Authorization"] = "Bearer " + data["key"]
        body = {
            "model": "default-chat",
            "messages": [{"role": "user", "content": "/fail"}],
        }
        assert c.post("/v1/chat/completions", json=body).status_code == 200
    # A new gateway has no in-memory buckets or cached project state.
    with TestClient(app) as c:
        history = (
            c.get(
                f"/admin/projects/{data['id']}/requests",
                headers={"Authorization": "Bearer integration-test-only-operator"},
            )
            .raise_for_status()
            .json()
        )
        assert len(history) == 1
        assert history[0]["outcome"] == "ok"
        assert "secondary" in history[0]["route"]
        c.headers["Authorization"] = "Bearer " + data["key"]
        assert c.post("/v1/chat/completions", json=body).status_code == 429
