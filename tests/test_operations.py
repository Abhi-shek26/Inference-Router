import json
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as s
from fastapi.testclient import TestClient

import ops
from gateway.main import app
from gateway.migrations import migrate, version_table
from gateway.store import meta, projects

AUTH = {"Authorization": "Bearer test-operator-for-tracing"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_KEY", AUTH["Authorization"][7:])
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "test.db"))
    monkeypatch.setenv("IR_JSON_LOGS", "1")
    monkeypatch.setenv("CONSOLE_TRIAL_LIMIT", "0")
    monkeypatch.delenv("REDIS_URL", raising=False)
    with TestClient(app) as c:
        yield c


def test_request_trace(client, capsys):
    project = app.state.db.create("private-project", 50000, 60, "primary")
    response = client.post(
        "/v1/chat/completions?private=test-query-secret",
        headers={"Authorization": "Bearer " + project["key"]},
        json={
            "model": "default-chat",
            "stream": True,
            "messages": [{"role": "user", "content": "/interrupt secret-prompt"}],
        },
    )
    rid = response.headers["x-request-id"]
    assert app.state.db.history(project["id"])[0]["id"] == rid
    denied = client.get("/admin/projects")
    assert denied.status_code == 401 and denied.headers["x-request-id"] != rid
    log = capsys.readouterr().out
    for private in [
        "secret-prompt",
        project["key"],
        "private-project",
        "test-query-secret",
        AUTH["Authorization"],
    ]:
        assert private not in log
    entries = [json.loads(line) for line in log.splitlines()]
    assert entries[0]["outcome"] == "interrupted" and entries[0]["request_id"] == rid
    assert entries[1]["status"] == 401


def test_readiness(client, monkeypatch):
    assert client.get("/ready").json() == {
        "status": "ready",
        "checks": {"database": True},
    }

    async def broken():
        raise ConnectionError("sensitive details")

    monkeypatch.setattr(
        app.state.limiter, "redis", SimpleNamespace(ping=broken, aclose=AsyncMock())
    )
    monkeypatch.setattr(app.state.db, "ping", lambda: False)
    assert client.get("/health").is_success
    res = client.get("/ready")
    assert res.status_code == 503 and res.json()["checks"] == {
        "database": False,
        "redis": False,
    }
    assert "sensitive" not in res.text
    metrics = client.get("/metrics", headers=AUTH).text
    assert 'ir_dependency_up{dependency="redis"} 0' in metrics


def test_migration_preserves_projects(tmp_path):
    engine = s.create_engine("sqlite:///" + str(tmp_path / "upgrade.db"))
    try:
        meta.create_all(engine)
        with engine.begin() as db:
            db.execute(
                projects.insert().values(
                    id="existing", name="Test", budget=100, rpm=20, preferred="adaptive"
                )
            )
            db.exec_driver_sql("DROP INDEX requests_project_time")
        with pytest.raises(RuntimeError):
            migrate(engine, check_only=True)
        assert (
            migrate(engine) == migrate(engine) == migrate(engine, check_only=True) == 2
        )
        with engine.begin() as db:
            assert db.scalar(s.select(projects.c.id)) == "existing"
            assert (
                s.inspect(db).get_indexes("requests")[0]["name"]
                == "requests_project_time"
            )
            db.execute(version_table.insert().values(version=999))
        with pytest.raises(RuntimeError, match="Unsupported"):
            migrate(engine)
    finally:
        engine.dispose()


def test_archive_and_disposable_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "ROOT", tmp_path)
    (tmp_path / "stack.local").write_text(
        json.dumps(dict(ADMIN_KEY="dummy", DB_PASSWORD="dummy"))
    )
    commands = []

    def fake(command, env, **kwargs):
        commands.append(command)
        if "pg_dump" in command:
            kwargs["stdout"].write(b"PGDMP-example")
        elif "pg_restore" in command:
            assert kwargs["stdin"].read() == b"PGDMP-example"
            raise subprocess.CalledProcessError(1, "pg_restore")

    monkeypatch.setattr(ops, "invoke", fake)
    path = ops.backup(tmp_path / "backups")
    with pytest.raises(subprocess.CalledProcessError):
        ops.lab("restore-check", archive=path)
    assert (
        path.exists() and "--exclude-table-data=public.operator_sessions" in commands[0]
    )
    assert commands[-1][-2:] == ["down", "--volumes"]
    assert commands[-1][1].startswith("ir-check-")
    assert all(c[1] == commands[-1][1] for c in commands[1:])

    def fail(*args, **kwargs):
        raise RuntimeError("dump failed")

    monkeypatch.setattr(ops, "invoke", fail)
    with pytest.raises(RuntimeError):
        ops.backup(path.parent)
    assert list(path.parent.iterdir()) == [path]
