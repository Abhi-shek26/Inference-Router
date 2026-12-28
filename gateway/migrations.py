"""Forward-only schema upgrades for SQLite and PostgreSQL."""

import sqlalchemy as s

from .store import meta

version_table = s.Table(
    "ir_schema", s.MetaData(), s.Column("version", s.Integer, primary_key=True)
)


def baseline(db):
    # Existing installations may predate console sessions and trial usage.
    meta.create_all(db)


def verify_layout(db):
    inspector = s.inspect(db)
    for table in meta.sorted_tables:
        columns = {col["name"] for col in inspector.get_columns(table.name)}
        missing = set(table.columns.keys()) - columns
        if missing:
            raise RuntimeError(
                f"Incompatible {table.name} table, missing {sorted(missing)}"
            )


def ensure_indexes(db):
    for table in meta.sorted_tables:
        for index in table.indexes:
            index.create(db, checkfirst=True)


STEPS = (baseline, ensure_indexes)


def migrate(engine, *, check_only=False):
    with engine.begin() as db:
        if not check_only:
            if db.dialect.name == "postgresql":
                db.execute(s.text("SELECT pg_advisory_xact_lock(792673109)"))
            elif db.dialect.name == "sqlite":
                db.exec_driver_sql("BEGIN IMMEDIATE")
            version_table.create(db, checkfirst=True)
        elif not s.inspect(db).has_table(version_table.name):
            raise RuntimeError("Run python -m gateway.migrations before starting")
        versions = list(
            db.scalars(
                s.select(version_table.c.version).order_by(version_table.c.version)
            )
        )
        if len(versions) > len(STEPS) or versions != list(range(1, len(versions) + 1)):
            raise RuntimeError("Unsupported database schema version")
        if check_only and len(versions) != len(STEPS):
            raise RuntimeError("Schema upgrade required")
        for i, step in enumerate(STEPS, 1):
            if i > len(versions):
                step(db)
                verify_layout(db)
                db.execute(version_table.insert().values(version=i))
        verify_layout(db)
    return len(STEPS)


if __name__ == "__main__":
    import os

    engine = s.create_engine(os.environ["DATABASE_URL"])
    try:
        print("Database schema version", migrate(engine))
    finally:
        engine.dispose()
