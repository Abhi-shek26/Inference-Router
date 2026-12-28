"""One isolated streaming check. Only --live can contact Qubrid."""

import argparse
import getpass
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values
from fastapi.testclient import TestClient

from gateway.main import app


def run_check(key=None):
    mode = "qubrid" if key else "simulation"
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ):
        os.environ.update(
            ROUTER_MODE=mode,
            ADMIN_KEY=secrets.token_urlsafe(32),
            DATABASE_URL="sqlite:///" + str(Path(folder) / "trial.db"),
            QUBRID_API_KEY=key or "",
            QUBRID_NO_PAID_BALANCE="confirmed" if key else "",
        )
        os.environ.pop("REDIS_URL", None)
        with TestClient(app) as client:
            project = app.state.db.create("Trial", 5000, 1, "primary")
            response = client.post(
                "/v1/chat/completions",
                headers={"Authorization": "Bearer " + project["key"]},
                json={
                    "model": "default-chat",
                    "messages": [{"role": "user", "content": "Reply with just OK."}],
                    "max_tokens": 256,
                    "stream": True,
                },
            )
            history = app.state.db.history(project["id"])
            route = history[0]["route"] if history else ""
            if response.status_code != 200:
                raise RuntimeError(
                    f"HTTP {response.status_code}, route {route}. No retry."
                )
            events = [
                line[5:].strip()
                for line in response.iter_lines()
                if line.startswith("data:")
            ]
            if (
                not events
                or events[-1] != "[DONE]"
                or len(history) != 1
                or history[0]["outcome"] != "ok"
            ):
                raise RuntimeError("Stream interrupted or ledger entry missing.")
            chunks = [json.loads(event) for event in events[:-1]]
            if not any(
                (choice.get("delta", {}).get("content") or "").strip()
                for chunk in chunks
                for choice in chunk["choices"]
            ):
                raise RuntimeError("Stream ended without visible text.")
            row = history[0]
            if not row["tokens"]:
                raise RuntimeError("Stream completed but token usage was missing.")
            print(
                f"{mode}: {route}, {row['tokens']} total tokens, {row['ms']} ms, stream complete."
            )


def trial_key():
    key = os.getenv("QUBRID_API_KEY", "").strip()
    if not key:
        values = dotenv_values(Path(__file__).with_name(".env"), interpolate=False)
        key = (values.get("QUBRID_API_KEY") or "").strip()
    return key or getpass.getpass("Qubrid API key (hidden): ").strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", help="Request one Qubrid trial completion"
    )
    if not parser.parse_args().live:
        return run_check()
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal for live mode.")
    print(
        "Check Qubrid Billing and the catalog first. This script cannot check your balance."
    )
    answer = input(
        "Unfunded account, no automatic payments, free GPT-OSS 120B calls left? Type TRIAL to send one request: "
    )
    if answer != "TRIAL":
        raise SystemExit("Cancelled. No request sent.")
    key = trial_key()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise SystemExit("Invalid key format. No request sent.")
    run_check(key)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
