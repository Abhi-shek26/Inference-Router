"""Opt-in test for a dedicated, disposable PostgreSQL and Redis pair."""

import os

import pytest
from fastapi.testclient import TestClient

from gateway.main import app


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"), reason="Requires dedicated services"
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
            "messages": [{"role": "user", "content": "sample"}],
        }
        assert c.post("/v1/chat/completions", json=body).status_code == 200
        assert c.post("/v1/chat/completions", json=body).status_code == 429
