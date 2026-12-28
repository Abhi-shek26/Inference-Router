import pytest
from fastapi.testclient import TestClient

from gateway.analytics import summarize
from gateway.main import app
from gateway.store import logs


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "analytics.db"))
    monkeypatch.setenv("ADMIN_KEY", "test-only-analytics-admin-key")
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "0")
    with TestClient(app) as c:
        yield c


def test_full_ledger(client):
    db = app.state.db
    pid = db.create("One", 100000, 60, "primary")["id"]
    other = db.create("Two", 100000, 60, "primary")["id"]
    now = 100000
    start = now - 3600
    entries = []

    def add(
        at, project=pid, route="primary", outcome="ok", ms=10, tokens=30, charge=100
    ):
        entries.append(
            dict(
                id=str(len(entries)),
                project=project,
                route=route,
                outcome=outcome,
                ms=ms,
                tokens=tokens,
                charge=charge,
                started=at,
            )
        )

    for i in range(105):
        add(start + i)
    add(start - 1)
    add(now)
    add(now - 1, other)
    add(start + 300, route="gpt-oss:503 > nemotron", ms=60)
    add(
        now - 1,
        route="nemotron:503",
        outcome="unavailable",
        tokens=None,
        charge=0,
        ms=40,
    )
    add(now - 2, route=None, outcome="pending", tokens=None, charge=999, ms=None)
    with db.engine.begin() as con:
        con.execute(logs.insert(), entries)
    result = summarize(db, pid, "1h", now)
    assert len(db.history(pid)) == 100
    t = result["total"]
    assert t["requests"] == 108 and t["pending"] == 1
    assert t["ok"] == 106 and t["failed"] == 1 and t["fallbacks"] == 1
    assert t["charge"] == 10600 and t["tokens"] == 3180 and t["unmetered"] == 1
    assert t["avg_ms"] == round(1150 / 107, 2)
    assert set(result["targets"]) == {"primary", "nemotron"}
    assert result["targets"]["nemotron"]["avg_ms"] == 50
    assert result["buckets"][0]["requests"] == 105
    assert result["buckets"][1]["requests"] == 1
    assert sum(x["requests"] for x in result["buckets"]) == 108


def test_project_analytics(client):
    pid = app.state.db.create("Report", 5000, 60, "primary")["id"]
    url = f"/admin/projects/{pid}/analytics"
    assert client.get(url).status_code == 401
    client.headers["Authorization"] = "Bearer test-only-analytics-admin-key"
    assert client.get("/admin/projects/unknown/analytics").status_code == 404
    assert client.get(url + "?window=all").status_code == 422
    for window, n in [("1h", 12), ("24h", 24), ("7d", 28), ("30d", 30)]:
        report = client.get(url, params={"window": window}).raise_for_status().json()
        assert report["targets"] == {} and len(report["buckets"]) == n
        assert report["total"]["avg_ms"] is None
