"""Shared FastAPI dependencies: app state, DB session, authentication, error mapping."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import Depends, HTTPException, Request

from app import security
from app.calendars.google import GoogleProvider
from app.config import Settings
from app.db import Database
from app.llm.assistant import ProposalStore
from app.llm.ollama import OllamaClient

COOKIE = "pa_session"


@dataclass
class AppState:
    settings: Settings
    db: Database
    ollama: OllamaClient
    google: GoogleProvider
    proposals: ProposalStore = field(default_factory=ProposalStore)
    login_limiter: security.RateLimiter = field(default_factory=security.RateLimiter)
    pair_limiter: security.RateLimiter = field(default_factory=lambda: security.RateLimiter(10, 600))
    oauth_pending: dict[str, Any] = field(default_factory=dict)


def state(request: Request) -> AppState:
    return request.app.state.pa


def session(request: Request):
    st = state(request)
    with st.db.session() as s:
        yield s


def require_auth(request: Request) -> dict:
    """Accepts the dashboard cookie (+ CSRF header on writes) or a device Bearer token."""
    st = state(request)
    auth = request.headers.get("authorization", "")
    with st.db.session() as s:
        if auth.lower().startswith("bearer "):
            sess = security.lookup_session(s, auth[7:].strip(), kind="device")
            if sess:
                return {"kind": "device", "id": sess.id, "name": sess.name}
            raise HTTPException(401, "Invalid or revoked device token.")
        sess = security.lookup_session(s, request.cookies.get(COOKIE, ""), kind="web")
        if not sess:
            raise HTTPException(401, "Please log in.")
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "pa":
            raise HTTPException(403, "Missing X-Requested-With header (CSRF protection).")
        return {"kind": "web", "id": sess.id}


Auth = Depends(require_auth)
