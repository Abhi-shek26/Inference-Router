from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .analytics import summarize
from .routing import SIMULATION_POLICIES
from .sessions import admin

router = APIRouter(prefix="/admin", dependencies=[Depends(admin)])


Preference = Literal["primary", "secondary", "adaptive", "cost", "complexity"]


def check_policy(request, policy):
    if policy in SIMULATION_POLICIES and not all(
        p.url.startswith("mock://") for p in request.app.state.providers
    ):
        raise HTTPException(422, "This policy is only available in simulation")


class RoutingUpdate(BaseModel):
    preferred: Preference


@router.post("/projects/{pid}/routing")
def update_routing(request: Request, pid: str, update: RoutingUpdate):
    check_policy(request, update.preferred)
    return request.app.state.db.set_preference(pid, update.preferred)


@router.get("/routing")
async def routing(request: Request, stream: bool = True, trial: bool = False):
    state = request.app.state
    return state.routing.rank(
        state.trial if trial else state.providers, state.circuits, stream
    )


class Project(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    budget: int = Field(gt=0, le=10**12)
    rpm: int = Field(default=60, ge=1, le=100000)
    preferred: Preference = "primary"


@router.post("/projects", status_code=201)
def create(request: Request, p: Project):
    check_policy(request, p.preferred)
    return request.app.state.db.create(**p.model_dump())


@router.get("/projects")
def overview(request: Request):
    return request.app.state.db.overview()


@router.get("/projects/{pid}/requests")
def history(request: Request, pid: str):
    return request.app.state.db.history(pid)


@router.post("/projects/{pid}/key")
def rotate(request: Request, pid: str, revoke: bool = False):
    return request.app.state.db.rotate(pid, revoke)


@router.get("/projects/{pid}/analytics")
def analytics(
    request: Request, pid: str, window: Literal["1h", "24h", "7d", "30d"] = "24h"
):
    return summarize(request.app.state.db, pid, window)


@router.get("/trial-usage")
def trial_usage(request: Request):
    """Report cumulative attempts even while the trial is disabled."""
    return {"used": request.app.state.db.trial_count()}
