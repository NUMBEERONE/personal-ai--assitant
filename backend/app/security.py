"""Authentication for a single-owner, local-first app.

* Owner key: generated on first start, written ONCE to data/ADMIN_KEY.txt (owner-only file).
  Only its SHA-256 hash is stored. Log in to the dashboard with it, then delete the file.
* Dashboard: HttpOnly + SameSite=Strict session cookie; state-changing requests must also send the
  `X-Requested-With: pa` header (blocks cross-site form posts - CSRF).
* Phones: pair with a short-lived 6-digit code -> long random device token (Bearer), revocable.
* Calendar feed (ICS subscription): its own random token, read-only, rotatable.
Tokens are random 32-byte values; only hashes are stored; comparisons are constant-time.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.models import Secret, Session
from app.timeutil import utcnow


def h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _get(s: DbSession, key: str) -> Secret | None:
    return s.get(Secret, key)


def ensure_admin_key(s: DbSession, data_dir: Path) -> Path | None:
    """Create the owner key on first start. Returns the file path when a new key was written."""
    if _get(s, "admin_key_hash"):
        return None
    key = secrets.token_urlsafe(24)
    s.add(Secret(key="admin_key_hash", value=h(key)))
    path = data_dir / "ADMIN_KEY.txt"
    data_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{key}\n\nUse this key to log in to the dashboard, then delete this file.\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def reset_admin_key(s: DbSession, data_dir: Path) -> Path:
    obj = _get(s, "admin_key_hash")
    if obj:
        s.delete(obj)
        s.flush()
    for sess in s.scalars(select(Session).where(Session.kind == "web")):
        sess.revoked = True
    return ensure_admin_key(s, data_dir)


def check_admin_key(s: DbSession, key: str) -> bool:
    obj = _get(s, "admin_key_hash")
    return bool(obj and key) and hmac.compare_digest(obj.value, h(key))


def new_session(s: DbSession, kind: str, name: str = "", hours: int | None = None) -> str:
    token = secrets.token_urlsafe(32)
    s.add(Session(token_hash=h(token), kind=kind, name=name[:80],
                  expires_at=utcnow() + timedelta(hours=hours) if hours else None))
    return token


def lookup_session(s: DbSession, token: str, kind: str | None = None) -> Session | None:
    if not token:
        return None
    sess = s.scalar(select(Session).where(Session.token_hash == h(token)))
    if not sess or sess.revoked or (kind and sess.kind != kind):
        return None
    if sess.expires_at and sess.expires_at < utcnow():
        return None
    sess.last_used_at = utcnow()
    return sess


def new_pairing_code(s: DbSession, minutes: int = 10) -> str:
    code = f"{secrets.randbelow(10**6):06d}"
    obj = _get(s, "pairing_code") or Secret(key="pairing_code", value="")
    obj.value, obj.expires_at = h(code), utcnow() + timedelta(minutes=minutes)
    s.merge(obj)
    attempts = _get(s, "pairing_attempts")
    if attempts:
        s.delete(attempts)
    return code


def redeem_pairing_code(s: DbSession, code: str) -> bool:
    obj = _get(s, "pairing_code")
    if not obj or not obj.expires_at or obj.expires_at < utcnow():
        return False
    attempts = _get(s, "pairing_attempts") or Secret(key="pairing_attempts", value="0")
    n = int(attempts.value) + 1
    if n > 5:  # brute-force guard: 5 wrong guesses burn the code
        s.delete(obj)
        return False
    if hmac.compare_digest(obj.value, h(code or "")):
        s.delete(obj)
        if s.get(Secret, "pairing_attempts"):
            s.delete(s.get(Secret, "pairing_attempts"))
        return True
    attempts.value = str(n)
    s.merge(attempts)
    return False


def rotate_feed_token(s: DbSession) -> str:
    token = secrets.token_urlsafe(24)
    s.merge(Secret(key="feed_token_hash", value=h(token)))
    return token


def check_feed_token(s: DbSession, token: str) -> bool:
    obj = _get(s, "feed_token_hash")
    return bool(obj and token) and hmac.compare_digest(obj.value, h(token))


class RateLimiter:
    """Small in-memory limiter for login attempts (per client IP)."""

    def __init__(self, limit: int = 8, window: int = 300):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.time()
        q = self.hits[key]
        while q and q[0] < now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True
