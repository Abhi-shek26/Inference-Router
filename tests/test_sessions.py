import time

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from gateway.main import app
from gateway.store import operator_sessions

ORIGIN = "http://127.0.0.1:8100"
KEY = "operator-for-session-tests"
BROWSER = {"X-IR-Console": "1", "Origin": ORIGIN}
SESSION = "/admin/session"


@pytest.fixture(autouse=True)
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "sessions.db"))
    monkeypatch.setenv("ADMIN_KEY", KEY)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "0")


def login(client, days=7):
    return client.post(
        SESSION, json={"days": days}, headers={"Authorization": "Bearer " + KEY}
    )


@pytest.mark.parametrize("days", [0, 1, 7, 30])
def test_session_lifetime(days):
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as c:
        assert c.get(SESSION).json() == {"expires": None}
        before = int(time.time())
        result = login(c, days).raise_for_status()
        cookie = result.headers["set-cookie"].lower()
        assert (
            "httponly" in cookie
            and "samesite=strict" in cookie
            and "path=/admin" in cookie
        )
        assert KEY not in result.text + cookie
        seconds = days * 86400 or 28800
        assert (
            before + seconds <= result.json()["expires"] <= int(time.time()) + seconds
        )
        if days:
            assert f"max-age={seconds}" in cookie
        else:
            assert "max-age" not in cookie
        assert c.get(SESSION).json() == result.json()
        assert c.get("/admin/projects").is_success
        assert (
            c.post(
                "/admin/projects", json={"name": "example", "budget": 10}
            ).status_code
            == 201
        )
        assert c.get("/metrics").status_code == 401
        assert (
            c.post(
                "/v1/chat/completions",
                json={
                    "model": "default-chat",
                    "messages": [{"role": "user", "content": "hello"}],
                },
            ).status_code
            == 401
        )
        assert c.delete(SESSION).is_success
        assert c.get("/admin/status").status_code == 401
        with app.state.db.engine.connect() as db:
            assert not db.execute(sa.select(operator_sessions)).all()


def test_restart_expiry_and_key_change(monkeypatch):
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as c:
        login(c).raise_for_status()
        jar = c.cookies
    with TestClient(app, base_url=ORIGIN, headers=BROWSER, cookies=jar) as c:
        assert c.get("/admin/status").is_success
        with app.state.db.engine.begin() as db:
            db.execute(operator_sessions.update().values(expires=int(time.time()) - 1))
        assert c.get("/admin/status").status_code == 401
        assert c.get(SESSION).json()["expires"] is None
        login(c).raise_for_status()
        jar = c.cookies
    monkeypatch.setenv("ADMIN_KEY", "updated-operator-key-for-test")
    with TestClient(app, base_url=ORIGIN, headers=BROWSER, cookies=jar) as c:
        assert c.get(SESSION).json()["expires"] is None
        assert c.get("/admin/status").status_code == 401


def test_browser_origin_and_duration():
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as c:
        assert login(c, 31).status_code == 422
        assert (
            c.post(
                SESSION, json={"days": 7}, headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 401
        )
        login(c).raise_for_status()
        assert (
            c.delete(SESSION, headers={"Origin": "http://127.0.0.1:3300"}).status_code
            == 403
        )
        assert c.get("/admin/status").is_success
        assert c.get("/admin/projects", headers={"X-IR-Console": ""}).status_code == 403
    with TestClient(
        app, base_url="https://console.example", headers={"X-IR-Console": "1"}
    ) as c:
        assert "Secure" in login(c).headers["set-cookie"]
