from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from gateway.store import Store


def test_atomic_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "test.db"))
    store = Store()
    p = store.authenticate(store.create("example", 100, 60, "primary")["key"])

    def attempt(_):
        try:
            return store.reserve(p, 50)
        except HTTPException as e:
            assert e.status_code == 402

    with ThreadPoolExecutor(10) as pool:
        reserved = list(filter(None, pool.map(attempt, range(20))))
    assert len(reserved) == 2
    for rid in reserved:
        store.finish(rid, "ok", "primary", 30, 20)
        store.finish(rid, "ok", "primary", 30, 20)
    assert store.overview()[0]["used"] == 40
    store.engine.dispose()
