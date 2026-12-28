import asyncio
import hmac
import json
import os
import time
from contextlib import asynccontextmanager

import anyio
import httpx
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from .admin import bearer, router
from .console import router as console_router
from .limits import Limiter
from .providers import Chat, Failure, configured, packets
from .reliability import Circuit, Metrics
from .store import Store


@asynccontextmanager
async def lifespan(app):
    state = app.state
    state.admin = os.getenv("ADMIN_KEY", "")
    if len(state.admin) < 20:
        raise RuntimeError("Set ADMIN_KEY to a random secret of at least 20 characters")
    state.providers = configured()
    state.quota_blocked = False
    state.metrics = Metrics()
    state.circuits = {p.name: Circuit() for p in state.providers}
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
app.include_router(console_router)


@app.get("/metrics")
async def metrics(key=Depends(bearer)):
    token = os.getenv("METRICS_TOKEN", "")
    if not hmac.compare_digest(key.encode(), app.state.admin.encode()) and not (
        len(token) >= 20 and hmac.compare_digest(key.encode(), token.encode())
    ):
        raise HTTPException(401, "Invalid metrics key")
    return app.state.metrics.render(app.state.circuits)


async def next_item(it, deadline):
    try:
        async with asyncio.timeout_at(deadline):
            return await anext(it)
    except TimeoutError:
        raise Failure(504) from None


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
    if state.providers[0].name == "qubrid":
        if state.quota_blocked:
            raise HTTPException(
                402, "Qubrid quota unavailable. Check your account before restart."
            )
        if (
            body.max_tokens > 1500
            or sum(len(m.content.encode()) for m in body.messages) > 16000
        ):
            raise HTTPException(
                422, "Qubrid trial limit: 16000 input bytes and 1500 output tokens"
            )
    await state.limiter.admit(p)
    providers = sorted(state.providers, key=lambda x: x.name != p.preferred)
    start = time.monotonic()
    rid = await asyncio.to_thread(db.reserve, p, estimate(body, providers))
    route = []
    deadline = asyncio.get_running_loop().time() + 90

    async def finish(outcome, charge=None, tokens=None):
        state.metrics.record(outcome, time.monotonic() - start, len(route) > 1)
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
        circuit = state.circuits[provider.name]
        ticket = circuit.acquire()
        if ticket is None:
            route.append(provider.name + ":open")
            continue
        route.append(provider.name)
        it = packets(state.client, provider, body)
        try:
            first = await next_item(
                it, min(deadline, asyncio.get_running_loop().time() + 30)
            )
        except Failure as exc:
            circuit.complete(ticket, not exc.retryable, exc.retry_after)
            await it.aclose()
            route[-1] += f":{exc.status}"
            if exc.status == 402 and provider.name == "qubrid":
                state.quota_blocked = True
                await finish("quota", 0)
                raise HTTPException(
                    402, "Qubrid quota unavailable. Live routing paused."
                ) from None
            if not exc.retryable:
                await finish("rejected", 0)
                raise HTTPException(
                    400 if exc.status in (400, 422) else 502,
                    "Upstream rejected request",
                ) from None
            continue
        except BaseException:
            circuit.complete(ticket, False)
            await finish("aborted")
            raise
        headers = {"X-Provider": provider.name, "X-Request-ID": rid}
        if not body.stream:
            circuit.complete(ticket, True)
            await it.aclose()
            await finish("ok", *cost(first, provider))
            return JSONResponse(first, headers=headers)

        async def events(first, provider, it, circuit, ticket):
            bill = cost(first, provider)
            outcome = "aborted"
            try:
                yield "data: " + json.dumps(first) + "\n\n"
                while True:
                    try:
                        item = await next_item(it, deadline)
                    except StopAsyncIteration:
                        break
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
                    circuit.complete(ticket, outcome == "ok")
                    await finish(outcome, *bill)

        return StreamingResponse(
            events(first, provider, it, circuit, ticket),
            media_type="text/event-stream",
            headers=headers,
        )
    await finish("unavailable", 0)
    raise HTTPException(503, "No provider available")
