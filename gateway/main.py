import json
import os
import time
import asyncio
from contextlib import asynccontextmanager
import httpx
import anyio
from fastapi import FastAPI, HTTPException, Depends
from fastapi.responses import StreamingResponse, JSONResponse
from .providers import configured, Chat, Failure, packets
from .admin import router, bearer
from .limits import Limiter
from .store import Store


@asynccontextmanager
async def lifespan(app):
    state = app.state
    state.admin = os.getenv("ADMIN_KEY", "")
    if len(state.admin) < 20:
        raise RuntimeError("Set ADMIN_KEY to a random secret of at least 20 characters")
    state.providers = configured()
    state.db = Store()
    state.limiter = Limiter()
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=4)) as client:
        state.client = client
        try:
            yield
        finally:
            if state.limiter.redis:
                await state.limiter.redis.aclose()
            state.db.engine.dispose()


app = FastAPI(title="InferenceRouter", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
def health():
    return {"status": "ok"}


def estimate(body, providers):
    size = 32 + sum(len(m.content.encode()) + 16 for m in body.messages)
    return max(size * p.input_rate + body.max_tokens * p.output_rate for p in providers)


def cost(packet, provider):
    usage = packet.get("usage") or {}
    if isinstance(usage, dict):
        a, b = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if all(type(x) is int and 0 <= x <= 10**8 for x in (a, b)):
            return (a * provider.input_rate + b * provider.output_rate, a + b)
    return (None, None)


@app.post("/v1/chat/completions")
async def chat(body: Chat, key=Depends(bearer)):
    state = app.state
    db = state.db
    p = await asyncio.to_thread(db.authenticate, key)
    await state.limiter.admit(p)
    providers = sorted(state.providers, key=lambda x: x.name != p.preferred)
    start = time.monotonic()
    rid = await asyncio.to_thread(db.reserve, p, estimate(body, providers))
    route = []

    async def finish(outcome, charge=None, tokens=None):
        with anyio.CancelScope(shield=True):
            await asyncio.to_thread(
                db.finish,
                rid,
                outcome,
                " > ".join(route),
                (time.monotonic() - start) * 1000,
                charge,
                tokens,
            )

    for provider in providers:
        route.append(provider.name)
        it = packets(state.client, provider, body)
        try:
            first = await anext(it)
        except Failure as exc:
            await it.aclose()
            route[-1] += f":{exc.status}"
            if not exc.retryable:
                await finish("rejected", 0)
                raise HTTPException(
                    400 if exc.status in (400, 422) else 502,
                    "Upstream rejected request",
                )
            continue
        except BaseException:
            await finish("aborted")
            raise
        headers = {"X-Provider": provider.name, "X-Request-ID": rid}
        if not body.stream:
            await it.aclose()
            await finish("ok", *cost(first, provider))
            return JSONResponse(first, headers=headers)

        async def events():
            bill = cost(first, provider)
            outcome = "aborted"
            try:
                yield "data: " + json.dumps(first) + "\n\n"
                async for item in it:
                    if item.get("usage"):
                        bill = cost(item, provider)
                    yield "data: " + json.dumps(item) + "\n\n"
                outcome = "ok"
                yield "data: [DONE]\n\n"
            except Failure:
                outcome = "interrupted"
                yield 'data: {"error":{"message":"stream interrupted"}}\n\n'
            finally:
                with anyio.CancelScope(shield=True):
                    await it.aclose()
                    await finish(outcome, *bill)

        return StreamingResponse(
            events(), media_type="text/event-stream", headers=headers
        )
    await finish("unavailable", 0)
    raise HTTPException(503, "No provider available")
