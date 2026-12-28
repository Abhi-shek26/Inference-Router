import hashlib
import os
import secrets
import time
import uuid
from datetime import datetime, timezone

import sqlalchemy as s
from fastapi import HTTPException

meta = s.MetaData()
projects = s.Table(
    "projects",
    meta,
    s.Column("id", s.String, primary_key=True),
    s.Column("name", s.String, nullable=False),
    s.Column("budget", s.BigInteger, nullable=False),
    s.Column("rpm", s.Integer, nullable=False),
    s.Column("preferred", s.String, nullable=False),
)
keys = s.Table(
    "api_keys",
    meta,
    s.Column("digest", s.String, primary_key=True),
    s.Column("project", s.ForeignKey("projects.id")),
    s.Column("prefix", s.String),
)
ledger = s.Table(
    "monthly_usage",
    meta,
    s.Column("project", s.ForeignKey("projects.id"), primary_key=True),
    s.Column("month", s.String, primary_key=True),
    s.Column("used", s.BigInteger, nullable=False),
)
logs = s.Table(
    "requests",
    meta,
    s.Column("id", s.String, primary_key=True),
    s.Column("project", s.ForeignKey("projects.id")),
    s.Column("month", s.String),
    s.Column("started", s.Float),
    s.Column("charge", s.BigInteger),
    s.Column("outcome", s.String),
    s.Column("route", s.String),
    s.Column("ms", s.Float),
    s.Column("tokens", s.Integer),
)
s.Index("requests_project_time", logs.c.project, logs.c.started)


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def period():
    return datetime.now(timezone.utc).strftime("%Y-%m")


class Store:
    def __init__(self):
        url = os.getenv("DATABASE_URL", "sqlite:///router.db")
        # SQLite has one writer. Queue local transactions instead of competing for file locks.
        local = url.startswith("sqlite")
        options = (
            {"pool_size": 1, "max_overflow": 0} if local else {"pool_pre_ping": True}
        )
        self.engine = s.create_engine(url, **options)
        if local:
            with self.engine.connect() as db:
                db.exec_driver_sql("PRAGMA journal_mode=WAL")
        meta.create_all(self.engine)

    def create(self, name, budget, rpm, preferred):
        pid = uuid.uuid4().hex
        with self.engine.begin() as db:
            db.execute(
                projects.insert().values(
                    id=pid, name=name, budget=budget, rpm=rpm, preferred=preferred
                )
            )
        return {"id": pid, "key": self.rotate(pid)["key"]}

    def rotate(self, pid, revoke=False):
        key = "ir_" + secrets.token_urlsafe(32)
        with self.engine.begin() as db:
            if not db.scalar(
                s.select(projects.c.id).where(projects.c.id == pid).with_for_update()
            ):
                raise HTTPException(404, "Unknown project")
            db.execute(keys.delete().where(keys.c.project == pid))
            if not revoke:
                db.execute(
                    keys.insert().values(
                        project=pid, digest=digest(key), prefix=key[:10]
                    )
                )
        return {"key": None if revoke else key}

    def authenticate(self, token):
        with self.engine.connect() as db:
            p = (
                db.execute(
                    s.select(projects).join(keys).where(keys.c.digest == digest(token))
                )
                .mappings()
                .first()
            )
            if not p:
                raise HTTPException(401, "Invalid project key")
            return p

    def reserve(self, p, amount):
        rid = uuid.uuid4().hex
        month = period()
        with self.engine.begin() as db:
            db.execute(
                s.text(
                    "INSERT INTO monthly_usage(project,month,used) VALUES (:p,:m,0) ON CONFLICT(project,month) DO NOTHING"
                ),
                {"p": p.id, "m": month},
            )
            changed = db.execute(
                ledger.update()
                .where(
                    ledger.c.project == p.id,
                    ledger.c.month == month,
                    ledger.c.used + amount <= p.budget,
                )
                .values(used=ledger.c.used + amount)
            )
            if not changed.rowcount:
                raise HTTPException(402, "Monthly budget exceeded")
            db.execute(
                logs.insert().values(
                    id=rid,
                    project=p.id,
                    month=month,
                    started=time.time(),
                    outcome="pending",
                    charge=amount,
                )
            )
        return rid

    def finish(self, rid, outcome, route, ms, charge=None, tokens=None):
        with self.engine.begin() as db:
            row = db.execute(s.select(logs).where(logs.c.id == rid)).mappings().one()
            final = row.charge if charge is None else charge
            changed = db.execute(
                logs.update()
                .where(logs.c.id == rid, logs.c.outcome == "pending")
                .values(
                    outcome=outcome,
                    route=route,
                    ms=round(ms, 2),
                    charge=final,
                    tokens=tokens,
                )
            )
            if changed.rowcount:
                db.execute(
                    ledger.update()
                    .where(ledger.c.project == row.project, ledger.c.month == row.month)
                    .values(used=ledger.c.used + final - row.charge)
                )

    def overview(self):
        with self.engine.connect() as db:
            query = (
                s.select(
                    projects,
                    keys.c.prefix,
                    s.func.coalesce(ledger.c.used, 0).label("used"),
                )
                .outerjoin(keys)
                .outerjoin(
                    ledger,
                    s.and_(
                        ledger.c.project == projects.c.id, ledger.c.month == period()
                    ),
                )
                .order_by(projects.c.name)
            )
            return [dict(row) for row in db.execute(query).mappings()]

    def history(self, pid):
        with self.engine.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    s.select(logs)
                    .where(logs.c.project == pid)
                    .order_by(logs.c.started.desc())
                    .limit(100)
                ).mappings()
            ]
