"""Run an isolated service benchmark or rehearse a PostgreSQL backup."""

import argparse
import os
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def invoke(command, env, **options):
    subprocess.run(
        ["docker", "compose", *command], env=env, cwd=ROOT, check=True, **options
    )


def lab(action, requests=1000, concurrency=10, archive=None):
    env = dict(
        os.environ,
        IR_LAB_PASSWORD=secrets.token_urlsafe(24),
        COMPOSE_DISABLE_ENV_FILE="1",
    )
    project = ["-p", "ir-check-" + secrets.token_hex(8), "-f", "compose.bench.yaml"]
    if action == "config":
        invoke(project + ["config", "--quiet"], env)
        return
    try:
        if action == "bench":
            invoke(
                project
                + [
                    "run",
                    "--build",
                    "--rm",
                    "-T",
                    "runner",
                    "python",
                    "-m",
                    "bench.run",
                    "--services",
                    "--requests",
                    str(requests),
                    "--concurrency",
                    str(concurrency),
                ],
                env,
            )
        elif action == "restore-check":
            invoke(project + ["up", "--wait", "-d", "benchdb"], env)
            db = project + ["exec", "-T", "benchdb"]
            with archive.open("rb") as data:
                invoke(
                    db
                    + [
                        "pg_restore",
                        "--no-owner",
                        "--no-privileges",
                        "--single-transaction",
                        "-U",
                        "bench",
                        "-d",
                        "ir_bench",
                    ],
                    env,
                    stdin=data,
                )
            invoke(
                db
                + [
                    "psql",
                    "-U",
                    "bench",
                    "-d",
                    "ir_bench",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-c",
                    "SELECT (SELECT count(*) FROM projects) AS projects, (SELECT count(*) FROM requests) AS requests, (SELECT count(*) FROM monthly_usage) AS monthly_rows;",
                ],
                env,
            )
            print(
                "Archive restored into the disposable database and ledger tables read."
            )
    finally:
        # The random project has no external volumes and cannot name the local stack.
        invoke(project + ["down", "--volumes"], env)


def backup(directory):
    import json

    env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
    values = json.loads((ROOT / "stack.local").read_text())
    env.update(ADMIN_KEY=values["ADMIN_KEY"], DB_PASSWORD=values["DB_PASSWORD"])
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = (
        "ledger-"
        + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + secrets.token_hex(4)
    )
    target = directory / (name + ".dump")
    partial = directory / (name + ".partial")
    try:
        with partial.open("xb") as out:
            if os.name == "posix":
                os.fchmod(out.fileno(), 0o600)
            invoke(
                [
                    "-p",
                    "ir-local",
                    "-f",
                    "compose.yaml",
                    "exec",
                    "-T",
                    "db",
                    "pg_dump",
                    "-U",
                    "router",
                    "-d",
                    "router",
                    "-Fc",
                    "--exclude-table-data=public.operator_sessions",
                ],
                env,
                stdout=out,
            )
        with partial.open("rb") as check:
            if check.read(5) != b"PGDMP":
                raise RuntimeError("No PostgreSQL archive header")
        partial.rename(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    print("Database archive:", target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("config")
    bench = sub.add_parser("bench")
    bench.add_argument("--requests", type=int, default=1000)
    bench.add_argument("--concurrency", type=int, default=10)
    default = (
        Path(os.getenv("LOCALAPPDATA", str(Path.home())))
        / "InferenceRouter"
        / "backups"
    )
    dump = sub.add_parser("backup")
    dump.add_argument("--directory", type=Path, default=default)
    dump.add_argument("--verify", action="store_true")
    sub.add_parser("restore-check").add_argument("archive", type=Path)
    args = parser.parse_args()
    if args.action == "backup":
        path = backup(args.directory)
        if args.verify:
            lab("restore-check", archive=path)
    elif args.action == "bench":
        if not 1 <= args.requests <= 100000 or not 1 <= args.concurrency <= min(
            100, args.requests
        ):
            parser.error("Invalid request count or concurrency")
        lab("bench", args.requests, args.concurrency)
    elif args.action == "restore-check":
        if not args.archive.is_file():
            parser.error("Archive missing")
        lab("restore-check", archive=args.archive)
    else:
        lab("config")


if __name__ == "__main__":
    main()
