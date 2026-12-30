import time
from contextlib import aclosing
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from .operations import readiness, trace
from .providers import Chat, Failure, Message, configured, simulate
from .routing import simulation_plan
from .sessions import admin

web = Path(__file__).resolve().parent.parent / "web"
router = APIRouter()


@router.get("/admin/monitor", dependencies=[Depends(admin)])
async def monitor(request: Request):
    state = request.app.state
    checks = await readiness(state)
    m = state.metrics
    total = sum(m.counts.values())
    return {
        "checks": checks,
        "requests": total,
        "outcomes": dict(m.counts),
        "fallbacks": m.fallbacks,
        "mean_ms": round(m.seconds * 1000 / total, 1) if total else None,
        "circuits": {
            name: "probing"
            if c.probing
            else "open"
            if c.until > c.clock()
            else "recovering"
            if c.until
            else "closed"
            for name, c in state.circuits.items()
        },
    }


@router.get("/demo", include_in_schema=False)
def demo():
    return FileResponse(web / "demo.html")


@router.post("/demo/run/{scenario}")
async def run_demo(scenario: Literal["normal", "fallback", "cost", "complexity"]):
    # Fixed inputs and isolated mocks, even on a deployment with live credentials.
    prompts = {
        "normal": "Explain gravity",
        "fallback": "/fail Explain gravity",
        "cost": "Summarize the meeting",
        "complexity": "Design a queue and analyze its time complexity",
    }
    body = Chat(
        model="default-chat", messages=[Message(role="user", content=prompts[scenario])]
    )
    return await simulate_request(body, scenario)


class GuestPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    prompt: str = Field(min_length=1, max_length=500)
    policy: Literal["primary", "secondary", "cost", "complexity"] = "primary"


@router.post("/guest/run")
async def guest_run(data: GuestPrompt):
    body = Chat(
        model="default-chat", messages=[Message(role="user", content=data.prompt)]
    )
    return await simulate_request(body, data.policy, guest=True)


async def simulate_request(body: Chat, scenario: str, *, guest: bool = False):
    # Never use the configured live providers, operator session or project store.
    providers = configured("simulation")
    reason = "Primary first"
    if scenario == "secondary":
        providers.reverse()
        reason = "Secondary first"
    if scenario in {"cost", "complexity"}:
        providers, decision = simulation_plan(body, providers, scenario)
        reason = decision["reason"]
    start = time.monotonic()
    steps = []
    for provider in providers:
        try:
            async with aclosing(simulate(provider, body)) as stream:
                packet = await anext(stream)
        except Failure as exc:
            steps.append({"name": provider.name, "status": exc.status})
            if not exc.retryable:
                break
            continue
        steps.append({"name": provider.name, "status": 200})
        usage = packet["usage"]
        return {
            "id": trace.get()["request_id"],
            "steps": steps,
            "reason": reason,
            "tokens": usage["total_tokens"],
            "charge": usage["prompt_tokens"] * provider.input_rate
            + usage["completion_tokens"] * provider.output_rate,
            "ms": round(1000 * (time.monotonic() - start), 2),
            "reply": packet["choices"][0]["message"]["content"],
        }
    if guest:
        return {
            "id": trace.get()["request_id"],
            "steps": steps,
            "reason": reason,
            "tokens": 0,
            "charge": 0,
            "ms": round((time.monotonic() - start) * 1000, 2),
            "reply": "No provider returned an answer.",
        }
    return PlainTextResponse("Simulation unavailable", status_code=503)


@router.get("/admin/status", dependencies=[Depends(admin)])
def status(request: Request):
    state = request.app.state
    if state.trial:
        return {
            "mode": "Simulation",
            "trial": {
                "limit": state.trial_limit,
                "used": state.db.trial_count(),
                "paused": state.quota_blocked,
                "project_id": state.live_project or None,
                **({"solveai_only": True} if state.solveai_only else {}),
            },
        }
    simulated = all(p.url.startswith("mock://") for p in request.app.state.providers)
    if request.app.state.providers[0].name == "qubrid":
        return {"mode": "Qubrid trial"}
    return {"mode": "Simulation" if simulated else "Live providers"}


@router.get("/guest", include_in_schema=False)
@router.get("/", include_in_schema=False)
def index():
    if not (web / "dist/app.js").is_file():
        return PlainTextResponse(
            "Build web/ with npm install and npm run build. API docs: /docs"
        )
    return FileResponse(web / "index.html")


@router.get("/dist/app.js", include_in_schema=False)
def script():
    return FileResponse(web / "dist/app.js", media_type="text/javascript")


@router.get("/style.css", include_in_schema=False)
def styles():
    return FileResponse(web / "style.css", media_type="text/css")
