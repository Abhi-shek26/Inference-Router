"""Start a local Docker environment with simulated checks and check it end to end."""

import base64
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMPOSE = [
    "docker",
    "compose",
    "-p",
    "ir-local",
    "-f",
    "compose.yaml",
    "-f",
    "compose.monitor.yaml",
]
NAMES = ("ADMIN_KEY", "DB_PASSWORD", "METRICS_TOKEN", "GRAFANA_PASSWORD")


def environment():
    path = ROOT / "stack.local"
    if not path.exists():
        with path.open("x") as out:
            json.dump(
                {name: secrets.token_urlsafe(32) for name in NAMES}, out, indent=2
            )
    values = json.loads(path.read_text())
    env = os.environ.copy()
    env.update({name: values[name] for name in NAMES})
    for prefix in ("PRIMARY_", "SECONDARY_", "QUBRID_"):
        for suffix in (
            "KEY",
            "URL",
            "MODEL",
            "INPUT_RATE",
            "OUTPUT_RATE",
            "API_KEY",
            "NO_PAID_BALANCE",
        ):
            env[prefix + suffix] = ""
    env.update(
        CONSOLE_TRIAL_LIMIT="0",
        QUBRID_PROJECT_ID="",
        ROUTER_MODE="simulation",
        API_PORT="8100",
        COMPOSE_DISABLE_ENV_FILE="1",
    )
    (ROOT / "metrics.local").write_text(values["METRICS_TOKEN"], encoding="ascii")
    return env


def fetch(path, authorization=None, data=None, port=8100):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}" + path, headers={"Content-Type": "application/json"}
    )
    if authorization:
        req.add_header("Authorization", authorization)
    if data is not None:
        req.data = json.dumps(data).encode()
    with urllib.request.urlopen(req, timeout=5) as res:
        return json.load(res)


def wait_for(check, description):
    for _ in range(40):
        try:
            if check():
                return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError("Timed out waiting for " + description)


def fallback_count(env):
    req = urllib.request.Request(
        "http://127.0.0.1:8100/metrics",
        headers={"Authorization": "Bearer " + env["METRICS_TOKEN"]},
    )
    with urllib.request.urlopen(req, timeout=5) as res:
        for line in res:
            if line.startswith(b"ir_fallbacks_total "):
                return int(line.split()[1])
    raise RuntimeError("Gateway did not expose the fallback counter")


def verify(env):
    admin = "Bearer " + env["ADMIN_KEY"]
    wait_for(lambda: fetch("/health")["status"] == "ok", "API")
    wait_for(lambda: fetch("/ready")["status"] == "ready", "database and rate limiter")
    if fetch("/admin/status", admin)["mode"] != "Simulation":
        raise RuntimeError("Refusing live inference")
    before = fallback_count(env)
    path = "/admin/projects"
    project = fetch(
        path,
        admin,
        {"name": "Stack check " + secrets.token_hex(3), "budget": 5000, "rpm": 1},
    )
    try:
        key = "Bearer " + project["key"]
        data = {
            "model": "default-chat",
            "messages": [{"role": "user", "content": "/fail"}],
        }

        def call():
            return fetch("/v1/chat/completions", key, data)

        call()
        expected = fallback_count(env)
        if expected <= before:
            raise RuntimeError("Fallback counter did not increase")
        try:
            call()
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
        else:
            raise RuntimeError("Second request bypassed the limiter")
        history = fetch(path + "/" + project["id"] + "/requests", admin)
        if (
            len(history) != 1
            or history[0]["outcome"] != "ok"
            or "secondary" not in history[0]["route"]
        ):
            raise RuntimeError("Ledger or fallback check failed")
        report = fetch(path + "/" + project["id"] + "/analytics?window=1h", admin)
        total = report["total"]
        if (
            total["requests"] != 1
            or total["fallbacks"] != 1
            or total["tokens"] != history[0]["tokens"]
            or report["targets"].get("secondary", {}).get("ok") != 1
        ):
            raise RuntimeError("Project analytics do not match the request ledger")
        print("Verified project analytics against the simulated fallback request.")
    finally:
        fetch(path + "/" + project["id"] + "/key?revoke=true", admin, {})
    grafana = (
        "Basic "
        + base64.b64encode(("admin:" + env["GRAFANA_PASSWORD"]).encode()).decode()
    )
    wait_for(
        lambda: fetch("/api/dashboards/uid/ir-ops", grafana, port=3300).get(
            "dashboard"
        ),
        "Grafana dashboard",
    )

    def scraped():
        query = (
            "/api/datasources/proxy/uid/ir-prom/api/v1/query?query=ir_fallbacks_total"
        )
        results = fetch(query, grafana, port=3300)["data"]["result"]
        return any(float(r["value"][1]) >= expected for r in results)

    wait_for(scraped, "Prometheus scrape via Grafana")

    def rules_loaded():
        data = fetch(
            "/api/datasources/proxy/uid/ir-prom/api/v1/rules", grafana, port=3300
        )["data"]
        names = {rule["name"] for group in data["groups"] for rule in group["rules"]}
        return {
            "RouterUnreachable",
            "RouterDependencyDown",
            "RouterHighFailureRate",
        } <= names

    wait_for(rules_loaded, "Prometheus alert rules")
    print("Verified readiness and three Prometheus alert rules.")
    print("Verified fallback, PostgreSQL history, Redis limiting and Grafana metrics.")
    print("Console http://127.0.0.1:8100 | Grafana http://127.0.0.1:3300 (admin)")
    print("Private login values are in stack.local. Never share this file.")


def main():
    os.chdir(ROOT)
    action = sys.argv[1] if len(sys.argv) > 1 else "up"
    if action == "trial":
        from trial import trial_key

        if len(sys.argv) > 4:
            raise SystemExit("Use trial [cumulative limit] [project ID].")
        project_id = sys.argv[3] if len(sys.argv) == 4 else ""
        if project_id and (
            len(project_id) != 32
            or any(c not in "0123456789abcdef" for c in project_id)
        ):
            raise SystemExit("Invalid project ID.")
        limit = int(sys.argv[2]) if len(sys.argv) >= 3 else 1
        if not 1 <= limit <= 100:
            raise SystemExit("Provide a cumulative limit from 1 to 100.")
        print(
            f"Enable up to {limit} cumulative Qubrid attempts shared with the console."
        )
        if project_id:
            print(
                f"Allow explicit API trials for project {project_id}. Each model attempt counts."
            )
        if (
            not sys.stdin.isatty()
            or input(
                "Unfunded Qubrid account, no automatic payments and free calls left for the selected Qubrid models? Type TRIAL: "
            )
            != "TRIAL"
        ):
            raise SystemExit("Cancelled before loading the key.")
        key = trial_key()
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise SystemExit("Invalid key format.")
    elif action not in ("up", "down", "config"):
        raise SystemExit("Use up, down, config or trial [cumulative limit].")
    commands = {
        "trial": ["up", "--build", "-d"],
        "up": ["up", "--build", "-d"],
        "down": ["down"],
        "config": ["config", "--quiet"],
    }
    env = environment()
    if action == "trial":
        env.update(
            CONSOLE_TRIAL_LIMIT=str(limit),
            QUBRID_PROJECT_ID=project_id,
            QUBRID_API_KEY=key,
            QUBRID_NO_PAID_BALANCE="confirmed",
        )
    subprocess.run(COMPOSE + commands[action], env=env, check=True)
    if action in ("up", "trial"):
        verify(env)
        info = fetch("/admin/status", "Bearer " + env["ADMIN_KEY"])
        if action == "trial":
            if info.get("trial", {}).get("limit") != limit:
                raise RuntimeError("Console trial configuration did not take effect.")
            print(
                f"Qubrid console enabled. Used {info['trial']['used']} of {limit} attempts. Reload the dashboard."
            )
        elif "trial" in info:
            raise RuntimeError("Console trial is still enabled.")


if __name__ == "__main__":
    main()
