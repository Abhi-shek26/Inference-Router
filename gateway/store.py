import hashlib
import os
import secrets
import time
import uuid
from datetime import datetime, timezone

import sqlalchemy as s
from fastapi import HTTPException

meta = s.MetaData()
operator_sessions = s.Table(
    "operator_sessions",
    meta,
    s.Column("digest", s.String, primary_key=True),
    s.Column("expires", s.BigInteger, nullable=False, index=True),
)
trial_usage = s.Table(
    "console_trial_usage",
    meta,
    s.Column("id", s.Integer, primary_key=True),
    s.Column("attempts", s.Integer, nullable=False),
)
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


# Reuse statement structures on the request path. Only bound values vary by call.
_AUTH = s.select(projects).join(keys).where(keys.c.digest == s.bindparam("key_digest"))
_RESERVE = s.text("""
    INSERT INTO monthly_usage(project, month, used)
    VALUES (:pid, :period, :amount)
    ON CONFLICT(project, month) DO UPDATE
    SET used = monthly_usage.used + excluded.used
    WHERE monthly_usage.used + excluded.used <= :budget
""")
_NEW_LOG = logs.insert()
_HOLD = s.select(logs.c.project, logs.c.month, logs.c.charge).where(
    logs.c.id == s.bindparam("rid")
)
_FINALIZE = (
    logs.update()
    .where(logs.c.id == s.bindparam("rid"), logs.c.outcome == "pending")
    .values(
        outcome=s.bindparam("result"),
        route=s.bindparam("path"),
        ms=s.bindparam("duration"),
        charge=s.bindparam("final"),
        tokens=s.bindparam("usage_count"),
    )
)
_ADJUST = (
    ledger.update()
    .where(
        ledger.c.project == s.bindparam("pid"), ledger.c.month == s.bindparam("period")
    )
    .values(used=ledger.c.used + s.bindparam("delta"))
)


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
        from .migrations import migrate

        try:
            migrate(self.engine, check_only=os.getenv("IR_SCHEMA_MODE") == "check")
        except Exception:
            self.engine.dispose()
            raise

    def ping(self):
        with self.engine.connect() as db:
            return db.scalar(s.select(s.literal(1))) == 1

    def new_session(self, old, token_hash, expires):
        with self.engine.begin() as db:
            db.execute(
                operator_sessions.delete().where(
                    s.or_(
                        operator_sessions.c.digest == old,
                        operator_sessions.c.expires <= int(time.time()),
                    )
                )
            )
            db.execute(
                operator_sessions.insert().values(digest=token_hash, expires=expires)
            )

    def session_expiry(self, token_hash):
        with self.engine.connect() as db:
            return db.scalar(
                s.select(operator_sessions.c.expires).where(
                    operator_sessions.c.digest == token_hash,
                    operator_sessions.c.expires > int(time.time()),
                )
            )

    def revoke_session(self, token_hash):
        with self.engine.begin() as db:
            db.execute(
                operator_sessions.delete().where(
                    operator_sessions.c.digest == token_hash
                )
            )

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
            p = db.execute(_AUTH, {"key_digest": digest(token)}).mappings().first()
            if not p:
                raise HTTPException(401, "Invalid project key")
            return p

    def trial_count(self):
        with self.engine.connect() as db:
            return (
                db.scalar(s.select(trial_usage.c.attempts).where(trial_usage.c.id == 1))
                or 0
            )

    def claim_trial(self, limit):
        with self.engine.begin() as db:
            return self._claim(db, limit)

    @staticmethod
    def _claim(db, limit):
        db.execute(
            s.text(
                "INSERT INTO console_trial_usage(id,attempts) VALUES (1,0) ON CONFLICT(id) DO NOTHING"
            )
        )
        changed = db.execute(
            trial_usage.update()
            .where(trial_usage.c.id == 1, trial_usage.c.attempts < limit)
            .values(attempts=trial_usage.c.attempts + 1)
        )
        return bool(changed.rowcount)

    def reserve(self, p, amount, trial_limit=0, *, request_id=None):
        rid = request_id or uuid.uuid4().hex
        month = period()
        with self.engine.begin() as db:
            if trial_limit and not self._claim(db, trial_limit):
                raise HTTPException(429, "Console trial limit reached")
            # The conflict predicate covers existing months. Check the insert path too.
            if amount > p.budget:
                raise HTTPException(402, "Monthly budget exceeded")
            changed = db.execute(
                _RESERVE, dict(pid=p.id, period=month, amount=amount, budget=p.budget)
            )
            if not changed.rowcount:
                raise HTTPException(402, "Monthly budget exceeded")
            db.execute(
                _NEW_LOG,
                dict(
                    id=rid,
                    project=p.id,
                    month=month,
                    started=time.time(),
                    outcome="pending",
                    charge=amount,
                ),
            )
        return rid

    def finish(self, rid, outcome, route, ms, charge=None, tokens=None):
        with self.engine.begin() as db:
            row = db.execute(_HOLD, {"rid": rid}).one()
            final = row.charge if charge is None else charge
            changed = db.execute(
                _FINALIZE,
                dict(
                    rid=rid,
                    result=outcome,
                    path=route,
                    duration=round(ms, 2),
                    final=final,
                    usage_count=tokens,
                ),
            )
            if changed.rowcount:
                db.execute(
                    _ADJUST,
                    dict(pid=row.project, period=row.month, delta=final - row.charge),
                )

    def set_preference(self, pid, preferred):
        with self.engine.begin() as db:
            result = db.execute(
                projects.update()
                .where(projects.c.id == pid)
                .values(preferred=preferred)
            )
            if not result.rowcount:
                raise HTTPException(404, "Unknown project")
        return {"preferred": preferred}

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
