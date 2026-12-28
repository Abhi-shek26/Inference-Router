"""Bounded project aggregates over the full request ledger."""

import time

import sqlalchemy as s
from fastapi import HTTPException

from .store import logs, projects

# Number of buckets and seconds per bucket. Windows end at the query time.
WINDOWS = {"1h": (12, 300), "24h": (24, 3600), "7d": (28, 21600), "30d": (30, 86400)}


def counters():
    return dict(
        requests=0,
        ok=0,
        pending=0,
        failed=0,
        fallbacks=0,
        tokens=0,
        unmetered=0,
        charge=0,
        latency_sum=0.0,
        timed=0,
    )


def summarize(store, pid, window, now=None):
    end = time.time() if now is None else now
    count, width = WINDOWS[window]
    start = end - count * width
    # Explicit boundaries behave identically on PostgreSQL and SQLite.
    slot = s.case(
        *[(logs.c.started < start + (i + 1) * width, i) for i in range(count - 1)],
        else_=count - 1,
    )
    records = (
        s.select(
            slot.label("slot"),
            logs.c.route,
            logs.c.outcome,
            logs.c.tokens,
            logs.c.ms,
            logs.c.charge,
        )
        .where(logs.c.project == pid, logs.c.started >= start, logs.c.started < end)
        .subquery()
    )
    c = records.c
    query = s.select(
        c.slot,
        c.route,
        c.outcome,
        s.func.count().label("n"),
        s.func.sum(c.tokens).label("tokens"),
        s.func.count(c.tokens).label("metered"),
        s.func.sum(c.ms).label("latency"),
        s.func.count(c.ms).label("timed"),
        s.func.sum(c.charge).label("charge"),
    ).group_by(c.slot, c.route, c.outcome)
    buckets = [dict(start=start + i * width, **counters()) for i in range(count)]
    targets = {}
    total = counters()
    with store.engine.connect() as db:
        if not db.scalar(s.select(projects.c.id).where(projects.c.id == pid)):
            raise HTTPException(404, "Unknown project")
        for row in db.execute(query):
            path = (row.route or "").split(">")
            target = path[-1].strip().split(":")[0] or "unassigned"
            pending = row.outcome == "pending"
            groups = [total, buckets[row.slot]]
            if not pending:
                groups.append(targets.setdefault(target, counters()))
            for group in groups:
                group["requests"] += row.n
                if pending:
                    group["pending"] += row.n
                    continue
                group["ok" if row.outcome == "ok" else "failed"] += row.n
                if len(path) > 1:
                    group["fallbacks"] += row.n
                group["tokens"] += int(row.tokens or 0)
                group["unmetered"] += row.n - row.metered
                group["charge"] += int(row.charge or 0)
                group["latency_sum"] += row.latency or 0
                group["timed"] += row.timed
    for group in [total, *buckets, *targets.values()]:
        latency = group.pop("latency_sum")
        timed = group.pop("timed")
        group["avg_ms"] = round(latency / timed, 2) if timed else None
    return dict(
        start=start, end=end, width=width, total=total, buckets=buckets, targets=targets
    )
