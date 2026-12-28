"""Launch an isolated loopback server and exercise only simulated upstreams."""

import asyncio
import math
import os
import secrets
import socket
import tempfile
import time
from pathlib import Path

import httpx
import uvicorn


async def run(folder):
    os.environ["ROUTER_MODE"] = "simulation"
    os.environ["ADMIN_KEY"] = secrets.token_urlsafe(32)
    os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(folder) / "bench.db")
    for k in ["PRIMARY_URL", "SECONDARY_URL", "REDIS_URL"]:
        os.environ.pop(k, None)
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
                assert (await c.get("/admin/status", headers=admin)).json()[
                    "mode"
                ] == "Simulation"
                if Path("web/dist/app.js").exists():
                    for path in ["/", "/style.css", "/dist/app.js"]:
                        (await c.get(path)).raise_for_status()
                project = (
                    (
                        await c.post(
                            "/admin/projects",
                            headers=admin,
                            json={"name": "Bench", "rpm": 5000, "budget": 10000000},
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                headers = {"Authorization": "Bearer " + project["key"]}
                sem = asyncio.Semaphore(10)

                async def call(i):
                    async with sem:
                        start = time.perf_counter()
                        fallback = i % 10 == 0
                        r = await c.post(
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
                        r.raise_for_status()
                        return (time.perf_counter() - start) * 1000, r.headers[
                            "x-provider"
                        ]

                await call(1)
                start = time.perf_counter()
                results = await asyncio.gather(*(call(i) for i in range(200)))
                elapsed = time.perf_counter() - start
                times = sorted(t for t, _ in results)
                print("200 requests, 10 concurrent, 20 injected primary failures")
                print("secondary responses:", sum(p == "secondary" for _, p in results))
                print(f"{200 / elapsed:.1f} requests/s")
                for q in [50, 95, 99]:
                    print(f"p{q}: {times[math.ceil(q * 2) - 1]:.2f} ms")
                history = await c.get(
                    "/admin/projects/" + project["id"] + "/requests", headers=admin
                )
                assert len(history.json()) == 100
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(run(folder))
