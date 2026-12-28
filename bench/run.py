"""Launch an isolated loopback server and exercise only simulated upstreams."""

import argparse
import asyncio
import json
import math
import os
import secrets
import socket
import tempfile
import time
from collections import Counter
from pathlib import Path

import httpx
import uvicorn


async def run(folder, requests=200, concurrency=10, services=False):
    os.environ["CONSOLE_TRIAL_LIMIT"] = "0"
    os.environ["ROUTER_MODE"] = "simulation"
    os.environ["ADMIN_KEY"] = secrets.token_urlsafe(32)
    os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(folder) / "bench.db")
    for k in ["PRIMARY_URL", "SECONDARY_URL", "REDIS_URL"]:
        os.environ.pop(k, None)
    if services:
        password = os.environ["IR_LAB_PASSWORD"]
        os.environ["DATABASE_URL"] = (
            f"postgresql+psycopg://bench:{password}@benchdb/ir_bench"
        )
        os.environ["REDIS_URL"] = "redis://benchcache:6379/0"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(
            "gateway.main:app", log_level="warning", access_log=False
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Server startup failed")
                await asyncio.sleep(0.05)
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                trust_env=False,
                timeout=15,
            ) as c:
                admin = {"Authorization": "Bearer " + os.environ["ADMIN_KEY"]}
                status = (
                    (await c.get("/admin/status", headers=admin))
                    .raise_for_status()
                    .json()
                )
                if status.get("mode") != "Simulation" or "trial" in status:
                    raise RuntimeError(
                        "Benchmark requires simulation with live trials disabled"
                    )
                ready = (await c.get("/ready")).raise_for_status().json()
                if services and ready["checks"] != {"database": True, "redis": True}:
                    raise RuntimeError("Shared services unavailable")
                if Path("web/dist/app.js").exists():
                    for path in ["/", "/style.css", "/dist/app.js"]:
                        (await c.get(path)).raise_for_status()
                project = (
                    (
                        await c.post(
                            "/admin/projects",
                            headers=admin,
                            json={"name": "Warmup", "rpm": 10, "budget": 100000},
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                headers = {"Authorization": "Bearer " + project["key"]}

                async def call(fallback):
                    return await c.post(
                        "/v1/chat/completions",
                        headers=headers,
                        json={
                            "model": "default-chat",
                            "messages": [
                                {
                                    "role": "user",
                                    "content": "/fail" if fallback else "hello",
                                }
                            ],
                        },
                    )

                (await call(False)).raise_for_status()
                project = (
                    (
                        await c.post(
                            "/admin/projects",
                            headers=admin,
                            json={
                                "name": "Bench",
                                "rpm": requests,
                                "budget": requests * 2000,
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                headers = {"Authorization": "Bearer " + project["key"]}
                pending = iter(range(requests))
                errors = Counter()
                routes = Counter()
                timings = []
                tokens = charge = recovered = 0

                async def worker():
                    nonlocal tokens, charge, recovered
                    for i in pending:
                        fallback = i % 10 == 0
                        begin = time.perf_counter()
                        try:
                            response = await call(fallback)
                            duration = (time.perf_counter() - begin) * 1000
                            response.raise_for_status()
                            body = response.json()
                            usage = body["usage"]
                            provider = response.headers["x-provider"]
                            expected = "Simulated response: " + (
                                "/fail" if fallback else "hello"
                            )
                            if body["choices"][0]["message"]["content"] != expected:
                                errors["invalid_reply"] += 1
                                continue
                            tokens += (
                                usage["prompt_tokens"] + usage["completion_tokens"]
                            )
                            charge += (
                                usage["prompt_tokens"] + 3 * usage["completion_tokens"]
                            )
                            routes[provider] += 1
                            recovered += int(fallback and provider == "secondary")
                            timings.append(duration)
                        except httpx.HTTPStatusError as exc:
                            errors[str(exc.response.status_code)] += 1
                        except (
                            httpx.RequestError,
                            ValueError,
                            KeyError,
                            IndexError,
                            TypeError,
                        ) as exc:
                            errors[type(exc).__name__] += 1
                        if (
                            requests >= 1000
                            and (len(timings) + errors.total()) % 1000 == 0
                        ):
                            print(
                                f"{len(timings) + errors.total()}/{requests} completed",
                                flush=True,
                            )

                start = time.perf_counter()
                await asyncio.gather(*(worker() for _ in range(concurrency)))
                elapsed = time.perf_counter() - start
                timings.sort()
                base = "/admin/projects/" + project["id"]
                history = (
                    (await c.get(base + "/requests", headers=admin))
                    .raise_for_status()
                    .json()
                )
                total = (
                    (await c.get(base + "/analytics?window=1h", headers=admin))
                    .raise_for_status()
                    .json()["total"]
                )
                projects = (
                    (await c.get("/admin/projects", headers=admin))
                    .raise_for_status()
                    .json()
                )
                used = next(p["used"] for p in projects if p["id"] == project["id"])
                verified = (
                    total["ok"] == requests
                    and total["requests"] == requests
                    and total["tokens"] == tokens
                    and total["charge"] == charge == used
                    and len(history) == min(requests, 100)
                    and total["fallbacks"] == routes["secondary"]
                )
                injected = (requests + 9) // 10
                summary = dict(
                    backend="postgres-redis" if services else "sqlite",
                    requests=requests,
                    concurrency=concurrency,
                    seconds=round(elapsed, 2),
                    ok=len(timings),
                    errors=dict(errors),
                    routes=dict(routes),
                    injected=injected,
                    recovered=recovered,
                    successful_rps=round(len(timings) / elapsed, 2),
                    ledger_verified=verified,
                    tokens=tokens,
                    charge_micro_usd=charge,
                )
                if timings:
                    for q in (50, 95, 99):
                        summary[f"p{q}_ms"] = round(
                            timings[math.ceil(len(timings) * q / 100) - 1], 2
                        )
                print(json.dumps(summary), flush=True)
                if errors or not verified or recovered != injected:
                    raise RuntimeError("Benchmark checks failed. See summary above.")
                return summary
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument(
        "--services", action="store_true", help="For the isolated Compose runner only"
    )
    args = parser.parse_args()
    if not 1 <= args.requests <= 100000 or not 1 <= args.concurrency <= min(
        args.requests, 100
    ):
        parser.error(
            "Use 1-100000 requests and 1-100 concurrent workers, at most one per request"
        )
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(run(folder, args.requests, args.concurrency, args.services))
