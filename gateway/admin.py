import hmac
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field


def bearer(authorization: str = Header("")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Bearer key required")
    return authorization[7:]


def admin(request: Request, key=Depends(bearer)):
    if not hmac.compare_digest(key.encode(), request.app.state.admin.encode()):
        raise HTTPException(401, "Invalid operator key")


router = APIRouter(prefix="/admin", dependencies=[Depends(admin)])


class Project(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    budget: int = Field(gt=0, le=10**12)
    rpm: int = Field(default=60, ge=1, le=100000)
    preferred: Literal["primary", "secondary"] = "primary"


@router.post("/projects", status_code=201)
def create(request: Request, p: Project):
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
