from concurrent.futures import ThreadPoolExecutor

import pytest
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


def test_budget_rejection_and_reconciliation(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "limits.db"))
    store = Store()
    try:
        project = store.authenticate(store.create("example", 100, 60, "primary")["key"])

        def rejected(amount):
            with pytest.raises(HTTPException) as exc:
                store.reserve(project, amount, trial_limit=5)
            assert exc.value.status_code == 402

        rejected(101)
        assert store.trial_count() == 0
        assert store.history(project.id) == []
        hold = store.reserve(project, 100)
        rejected(1)
        assert store.trial_count() == 0
        store.finish(hold, "ok", "primary", 20, charge=25, tokens=5)
        second = store.reserve(project, 75)
        rejected(1)
        store.finish(second, "unavailable", "primary:503", 10, charge=0)
        assert store.overview()[0]["used"] == 25
        assert len(store.history(project.id)) == 2
    finally:
        store.engine.dispose()


def test_concurrent_finalization_charges_once(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(tmp_path / "finish.db"))
    store = Store()
    try:
        project = store.authenticate(store.create("example", 100, 60, "primary")["key"])
        rid = store.reserve(project, 90)

        def finish(_):
            store.finish(rid, "ok", "primary", 12, charge=40, tokens=15)

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(finish, range(20)))
        assert store.overview()[0]["used"] == 40
        assert store.history(project.id)[0]["tokens"] == 15
    finally:
        store.engine.dispose()
