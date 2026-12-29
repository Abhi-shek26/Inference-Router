"""Render-only entry point for a single, simulation-only demo service."""

import os
from urllib.parse import parse_qs, urlsplit

import uvicorn


def configure(env):
    if (
        env.get("ROUTER_MODE", "simulation") != "simulation"
        or env.get("CONSOLE_TRIAL_LIMIT", "0") != "0"
        or env.get("QUBRID_API_KEY")
    ):
        raise ValueError("Remove live model settings from the free demo")
    if len(env.get("ADMIN_KEY", "").strip()) < 32:
        raise ValueError("Generate a private ADMIN_KEY of at least 32 characters")

    database = env.get("DATABASE_URL", "").strip()
    db = urlsplit(database)
    if (
        db.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}
        or not db.hostname
        or not db.path.strip("/")
        or parse_qs(db.query, keep_blank_values=True).get("sslmode")
        not in (["require"], ["verify-ca"], ["verify-full"])
    ):
        raise ValueError(
            "DATABASE_URL needs a PostgreSQL database and sslmode=require or stronger"
        )
    redis = urlsplit(env.get("REDIS_URL", "").strip())
    if redis.scheme != "rediss" or not redis.hostname or redis.query:
        raise ValueError(
            "REDIS_URL needs the rediss:// connection string without query options"
        )
    env["DATABASE_URL"] = "postgresql+psycopg:" + database.split(":", 1)[1]
    env["REDIS_URL"] = redis.geturl()
    return int(env.get("PORT", "10000"))


if __name__ == "__main__":
    port = configure(os.environ)
    # Only for Render's proxy-terminated web service. Local Docker keeps its CMD.
    uvicorn.run(
        "gateway.main:app",
        host="0.0.0.0",
        port=port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        access_log=False,
    )
