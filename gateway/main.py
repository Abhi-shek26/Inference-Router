import asyncio
import hmac
import json
import os
import time
from contextlib import asynccontextmanager
from typing import Literal

import anyio
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .admin import router
from .console import router as console_router
from .limits import Limiter
from .operations import RequestLog, readiness, trace
from .providers import Chat, Failure, Provider, configured, console_models, packets
from .reliability import Circuit, Metrics
from .routing import SIMULATION_POLICIES, Routing, simulation_plan
from .sessions import admin, bearer, sessions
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
    state.routing = Routing()
    state.circuits = {p.name: Circuit() for p in state.providers}
    state.trial_limit = int(os.getenv("CONSOLE_TRIAL_LIMIT", "0"))
    state.trial = []
    state.live_project = os.getenv("QUBRID_PROJECT_ID", "").strip()
    state.solveai_only = os.getenv("IR_SOLVEAI_TRIAL", "0") != "0"
    if state.solveai_only:
        # Also enforce Render's restrictions if started with uvicorn directly.
        from .free_demo import validate_trial

        validate_trial(os.environ)
    if state.trial_limit:
        if not 1 <= state.trial_limit <= 100 or not all(
            p.url.startswith("mock://") for p in state.providers
        ):
            raise ValueError(
                "Console trial requires simulation and a limit of 1 to 100"
            )
        if state.solveai_only:
            # Round both rates up to one microdollar per token for the ledger.
            state.trial = [
                Provider(
                    "gpt-oss",
                    "https://api.qubrid.com/api/v1/chat/completions",
                    "openai/gpt-oss-120b",
                    os.environ["QUBRID_API_KEY"].strip(),
                    1,
                    1,
                )
            ]
        else:
            state.trial = console_models()
        state.circuits.update({model.name: Circuit() for model in state.trial})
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
app.add_middleware(RequestLog)
app.include_router(sessions)
app.include_router(router)
app.include_router(console_router)


@app.get("/metrics")
async def metrics(key=Depends(bearer)):
    token = os.getenv("METRICS_TOKEN", "")
    if not hmac.compare_digest(key.encode(), app.state.admin.encode()) and not (
        len(token) >= 20 and hmac.compare_digest(key.encode(), token.encode())
    ):
        raise HTTPException(401, "Invalid metrics key")
    response = app.state.metrics.render(app.state.circuits)
    checks = await readiness(app.state)
    extra = "".join(
        f'ir_dependency_up{{dependency="{name}"}} {int(ok)}\n'
        for name, ok in checks.items()
    )
    return Response(response.body + extra.encode(), media_type=response.media_type)


async def next_item(it, deadline):
    try:
        async with asyncio.timeout_at(deadline):
            return await anext(it)
    except TimeoutError:
        raise Failure(504) from None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready():
    checks = await readiness(app.state)
    healthy = all(checks.values())
    return JSONResponse(
        {"status": "ready" if healthy else "unavailable", "checks": checks},
        status_code=200 if healthy else 503,
        headers={"Cache-Control": "no-store"},
    )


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
async def chat(
    body: Chat,
    key=Depends(bearer),
    x_qubrid_route: Literal["adaptive", "gpt-oss", "nemotron"] | None = Header(None),
):
    if x_qubrid_route is None:
        return await complete(body, key)
    return await project_trial(body, x_qubrid_route, key)


@app.post("/v1/qubrid/{model}/chat/completions")
async def project_trial(
    body: Chat, model: Literal["adaptive", "gpt-oss", "nemotron"], key=Depends(bearer)
):
    # A dedicated base URL lets clients opt in without changing their headers.
    state = app.state
    if not state.trial or not state.live_project:
        raise HTTPException(403, "Project trials disabled")
    if state.solveai_only and (
        model != "gpt-oss"
        or body.stream
        or body.max_tokens > 512
        or len(body.messages) > 2
        or sum(len(m.content.encode()) for m in body.messages) > 1024
    ):
        raise HTTPException(403, "Only bounded non-streaming GPT-OSS requests allowed")
    return await complete(body, key, state.live_project, model)


@app.post("/admin/projects/{pid}/trial", dependencies=[Depends(admin)])
async def console_trial(
    pid: str,
    body: Chat,
    model: Literal["gpt-oss", "nemotron", "adaptive"] = "gpt-oss",
    x_project_key: str = Header(""),
):
    if not app.state.trial or app.state.solveai_only:
        raise HTTPException(403, "Console trial disabled")
    return await complete(body, x_project_key, pid, model)


async def complete(body, key, pid=None, model=None):
    state = app.state
    db = state.db
    p = await asyncio.to_thread(db.authenticate, key)
    if pid is not None and p.id != pid:
        raise HTTPException(403, "Key belongs to another project")
    if pid is not None and state.solveai_only and p.name != "SolveAI Cloud":
        raise HTTPException(403, "SolveAI Cloud only")
    candidates = state.trial if pid is not None else state.providers
    if pid is not None and model != "adaptive":
        candidates = [provider for provider in candidates if provider.name == model]
    is_qubrid = pid is not None or candidates[0].name == "qubrid"
    if is_qubrid:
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
    policy = model or p.preferred
    decision = None
    if policy in SIMULATION_POLICIES:
        if not all(c.url.startswith("mock://") for c in candidates):
            raise HTTPException(
                409, "Choose a live routing policy before switching providers"
            )
        providers, decision = simulation_plan(body, candidates, policy)
    else:
        providers = state.routing.order(candidates, state.circuits, body.stream, policy)
    if pid is not None and all(
        row["blocked"]
        for row in state.routing.rank(providers, state.circuits, body.stream)
    ):
        raise HTTPException(503, "Selected models are temporarily unavailable")
    start = time.monotonic()
    rid = await asyncio.to_thread(
        db.reserve,
        p,
        estimate(body, providers),
        state.trial_limit if pid is not None else 0,
        request_id=trace.get()["request_id"],
    )
    route = []
    attempted = False
    deadline = asyncio.get_running_loop().time() + 90

    async def finish(outcome, charge=None, tokens=None):
        trace.get().update(outcome=outcome, route=" > ".join(route), tokens=tokens)
        if is_qubrid:
            state.metrics.live_requests += 1
            state.metrics.live_tokens += tokens or 0
            if pid is not None and tokens:
                state.metrics.model_tokens[provider.name] += tokens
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
        if pid is not None:
            try:
                claimed = not attempted or await asyncio.to_thread(
                    db.claim_trial, state.trial_limit
                )
            except BaseException:
                circuit.probing = False
                await finish("aborted", 0)
                raise
            if not claimed or state.quota_blocked:
                circuit.probing = False
                await finish("limited", 0)
                if state.quota_blocked:
                    raise HTTPException(402, "Qubrid quota unavailable")
                raise HTTPException(
                    429, "Console trial limit reached. No further model calls made."
                )
            attempted = True
            state.metrics.model_attempts[provider.name] += 1
        route.append(provider.name)
        attempt_start = time.monotonic()
        it = packets(state.client, provider, body)
        try:
            first = await next_item(
                it, min(deadline, asyncio.get_running_loop().time() + 30)
            )
        except Failure as exc:
            if exc.retryable:
                state.routing.observe(provider.name, body.stream, None)
            circuit.complete(ticket, not exc.retryable, exc.retry_after)
            await it.aclose()
            route[-1] += f":{exc.status}"
            if exc.status == 402 and is_qubrid:
                state.quota_blocked = True
                await finish("quota", 0)
                raise HTTPException(
                    402, "Qubrid quota unavailable. Live routing paused."
                ) from None
            if is_qubrid and exc.status == 429:
                await finish("throttled", 0)
                raise HTTPException(
                    429,
                    "Qubrid rate limit reached. Wait before trying again.",
                    headers={"Retry-After": str(exc.retry_after)}
                    if exc.retry_after
                    else None,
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
        elapsed = time.monotonic() - attempt_start
        headers = {"X-Provider": provider.name}
        if decision:
            headers["X-Routing-Decision"] = json.dumps(
                {**decision, "served": provider.name, "path": " > ".join(route)}
            )
        if not body.stream:
            if is_qubrid:
                choice = first["choices"][0]
                empty = not choice["message"]["content"].strip()
                limited = choice.get("finish_reason") == "length"
                if empty or limited:
                    outcome = (
                        ("empty_limit" if limited else "empty")
                        if empty
                        else "truncated"
                    )
                    state.routing.observe(provider.name, False, None)
                    circuit.complete(ticket, False)
                    await it.aclose()
                    await finish(outcome, *cost(first, provider))
                    raise HTTPException(
                        502, "Incomplete model answer. No automatic retry."
                    )
            state.routing.observe(provider.name, False, elapsed)
            circuit.complete(ticket, True)
            await it.aclose()
            charge, tokens = cost(first, provider)
            if is_qubrid and tokens is not None:
                first["usage"].setdefault("total_tokens", tokens)
            await finish("ok", charge, tokens)
            return JSONResponse(first, headers=headers)

        async def events(first, provider, it, circuit, ticket, elapsed):
            bill = cost(first, provider)
            outcome = "aborted"
            visible = False
            limited = False
            try:
                item = first
                while True:
                    if item.get("usage"):
                        bill = cost(item, provider)
                    if is_qubrid and item.get("choices"):
                        choice = item["choices"][0]
                        if not isinstance(choice, dict):
                            raise Failure(502)
                        delta = choice.get("delta") or {}
                        if not isinstance(delta, dict):
                            raise Failure(502)
                        text = delta.get("content")
                        if isinstance(text, str) and text.strip():
                            visible = True
                        if choice.get("finish_reason") == "length":
                            limited = True
                    yield "data: " + json.dumps(item) + "\n\n"
                    try:
                        item = await next_item(it, deadline)
                    except StopAsyncIteration:
                        break
                if is_qubrid and not visible:
                    outcome = "empty_limit" if limited else "empty"
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "error": {
                                    "code": outcome,
                                    "message": "No answer text returned",
                                }
                            }
                        )
                        + "\n\n"
                    )
                    return
                outcome = "ok"
                yield "data: [DONE]\n\n"
            except Failure:
                outcome = "interrupted"
                yield 'data: {"error":{"message":"stream interrupted"}}\n\n'
            finally:
                with anyio.CancelScope(shield=True):
                    await it.aclose()
                    if outcome != "aborted":
                        state.routing.observe(
                            provider.name, True, elapsed if outcome == "ok" else None
                        )
                    circuit.complete(ticket, outcome == "ok")
                    await finish(outcome, *bill)

        return StreamingResponse(
            events(first, provider, it, circuit, ticket, elapsed),
            media_type="text/event-stream",
            headers=headers,
        )
    await finish("unavailable", 0)
    raise HTTPException(503, "No provider available")
