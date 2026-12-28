from fastapi.testclient import TestClient

from gateway.main import app


def test_scraper_cannot_administer(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "stats.db"))
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("ADMIN_KEY", "test-operator-credential")
    monkeypatch.setenv("METRICS_TOKEN", "test-monitor-credential")
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer test-monitor-credential"
        assert c.get("/metrics").status_code == 200
        assert c.get("/admin/projects").status_code == 401
        c.headers["Authorization"] = "Bearer wrong"
        assert c.get("/metrics").status_code == 401
