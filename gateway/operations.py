"""Request correlation and bounded dependency probes."""

import asyncio
import json
import os
import time
import uuid
from contextvars import ContextVar

from starlette.datastructures import MutableHeaders

trace = ContextVar("trace", default=None)


class RequestLog:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start = time.monotonic()
        record = dict(
            event="request",
            request_id=uuid.uuid4().hex,
            method=scope["method"],
            status=500,
        )
        token = trace.set(record)

        async def response(message):
            if message["type"] == "http.response.start":
                record["status"] = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = record["request_id"]
                if scope["path"].startswith("/admin/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, response)
        except BaseException:
            record["outcome"] = "aborted"
            raise
        finally:
            trace.reset(token)
            if os.getenv("IR_JSON_LOGS") == "1":
                # Only log the route template, never an actual path, prompt or credential.
                record["endpoint"] = getattr(scope.get("route"), "path", "unmatched")
                record["elapsed_ms"] = round((time.monotonic() - start) * 1000, 2)
                record["timestamp"] = time.time()
                print(json.dumps(record, separators=(",", ":")), flush=True)


async def readiness(state):
    async def check(probe):
        try:
            async with asyncio.timeout(2):
                return bool(await probe())
        except Exception:
            return False

    checks = {"database": lambda: asyncio.to_thread(state.db.ping)}
    if state.limiter.redis is not None:
        checks["redis"] = state.limiter.redis.ping
    results = await asyncio.gather(*(check(probe) for probe in checks.values()))
    return dict(zip(checks, results, strict=True))
