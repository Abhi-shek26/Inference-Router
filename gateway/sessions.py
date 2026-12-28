"""Operator-only browser sessions. Raw tokens never enter the database."""

import hmac
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel

sessions = APIRouter(prefix="/admin/session")


def bearer(authorization: str = Header("")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Bearer key required")
    return authorization[7:]


def verify_key(request, key):
    if not hmac.compare_digest(key.encode(), request.app.state.admin.encode()):
        raise HTTPException(401, "Invalid operator key")


def browser(request: Request):
    url = request.url
    if url.scheme != "https" and url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise HTTPException(403, "Use HTTPS or a loopback address for browser sessions")
    origin = request.headers.get("origin")
    if (
        request.headers.get("x-ir-console") != "1"
        or (origin is not None and origin != f"{url.scheme}://{url.netloc}")
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        raise HTTPException(403, "Open the console on the gateway origin")


def cookie_name(request):
    return "ir_operator_" + str(
        request.url.port or (443 if request.url.scheme == "https" else 80)
    )


def fingerprint(request, token):
    origin = f"{request.url.scheme}://{request.url.netloc}"
    return hmac.digest(
        request.app.state.admin.encode(), f"{origin}|{token}".encode(), "sha256"
    ).hex()


def current(request):
    token = request.cookies.get(cookie_name(request))
    if token:
        return request.app.state.db.session_expiry(fingerprint(request, token))
    return None


def admin(request: Request):
    if "authorization" in request.headers:
        verify_key(request, bearer(request.headers["authorization"]))
        return
    if not request.cookies.get(cookie_name(request)):
        raise HTTPException(
            401, "Sign in to the console", headers={"X-Session-Expired": "1"}
        )
    browser(request)
    if not current(request):
        raise HTTPException(
            401, "Session expired. Sign in again.", headers={"X-Session-Expired": "1"}
        )


class Login(BaseModel):
    days: Literal[0, 1, 7, 30] = 0


@sessions.get("", dependencies=[Depends(browser)])
def restore(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"expires": current(request)}


@sessions.post("", dependencies=[Depends(browser)])
def login(request: Request, response: Response, body: Login, key=Depends(bearer)):
    verify_key(request, key)
    seconds = body.days * 86400 if body.days else 8 * 3600
    expires = int(time.time()) + seconds
    token = secrets.token_urlsafe(32)
    old = request.cookies.get(cookie_name(request), "")
    request.app.state.db.new_session(
        fingerprint(request, old), fingerprint(request, token), expires
    )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        cookie_name(request),
        token,
        max_age=seconds if body.days else None,
        path="/admin",
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
    )
    return {"expires": expires}


@sessions.delete("", dependencies=[Depends(browser)])
def logout(request: Request, response: Response):
    name = cookie_name(request)
    token = request.cookies.get(name)
    if token:
        request.app.state.db.revoke_session(fingerprint(request, token))
    response.delete_cookie(
        name,
        path="/admin",
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"signed_out": True}
