"""Fixtures: temp database/app, fixed clock helpers, fake Ollama and fake Google calendar."""
from __future__ import annotations

import dataclasses
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.calendars.base import CalendarProvider, ExternalCalendar, ExternalEvent
from app.config import load_settings
from app.db import Database
from app.llm.ollama import OllamaClient
from app.main import create_app
from app.services.events import EventInput
from app.timeutil import local_to_utc

TZ = "Asia/Kathmandu"
NOW = datetime(2026, 11, 27, 2, 15)          # Fri 27 Nov 2026 08:00 local
TOMORROW = date(2026, 11, 28)


def ev_input(title, d, hh, minutes=60, **kw):
    start = local_to_utc(d, time(hh), TZ)
    return EventInput(title, start, start + timedelta(minutes=minutes), **kw)


@pytest.fixture
def db(tmp_path):
    return Database(f"sqlite:///{(tmp_path / 't.db').as_posix()}", TZ)


class FakeOllama:
    """httpx transport that answers /api/tags and /api/chat with scripted JSON."""

    def __init__(self, replies=None, models=("qwen2.5:3b",), down=False):
        self.replies = list(replies or [])
        self.models = models
        self.down = down
        self.requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down", request=request)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in self.models]})
        body = json.loads(request.content)
        self.requests.append(body)
        reply = self.replies.pop(0) if self.replies else {"reply": "OK", "actions": []}
        return httpx.Response(200, json={"message": {"role": "assistant", "content": json.dumps(reply)}})

    def client(self) -> OllamaClient:
        return OllamaClient("http://ollama.test", "qwen2.5:3b", 5, transport=httpx.MockTransport(self.handler))


class FakeGoogle(CalendarProvider):
    name = "google"

    def __init__(self):
        self.store: dict[str, dict] = {}   # id -> {"ev": ExternalEvent}
        self.inserts = 0
        self.fail_next = False

    def connected(self):
        return True

    def client_configured(self):
        return True

    def list_calendars(self):
        return [ExternalCalendar("primary", "Me", True)]

    def list_events(self, calendar_id, time_min, time_max):
        return [v for v in self.store.values()]

    def upsert_event(self, calendar_id, event_id, body, new_id):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("network down")
        eid = event_id or new_id
        if not event_id and eid in self.store:      # Google would answer 409 -> provider updates
            pass
        else:
            self.inserts += 0 if event_id else 1
        start = datetime.fromisoformat(body["start"]["dateTime"]).astimezone().astimezone(__import__("datetime").timezone.utc).replace(tzinfo=None)
        end = datetime.fromisoformat(body["end"]["dateTime"]).astimezone(__import__("datetime").timezone.utc).replace(tzinfo=None)
        etag = f"e{len(self.store)}-{datetime.now().timestamp()}"
        ev = ExternalEvent(eid, etag, body["summary"], start, end)
        self.store[eid] = ev
        return ev

    def delete_event(self, calendar_id, event_id):
        if event_id in self.store:
            self.store[event_id].status = "cancelled"

    # helpers to simulate changes made in Google
    def remote_add(self, eid, title, start, end):
        self.store[eid] = ExternalEvent(eid, f"etag-{eid}-1", title, start, end)

    def remote_edit(self, eid, **changes):
        ev = self.store[eid]
        for k, v in changes.items():
            setattr(ev, k, v)
        ev.etag += "x"


@pytest.fixture
def app_client(tmp_path):
    settings = dataclasses.replace(load_settings(), data_dir=tmp_path, database_url=f"sqlite:///{(tmp_path / 'a.db').as_posix()}",
                                   timezone=TZ, web_dir=tmp_path / "noweb")
    fake = FakeOllama()
    app = create_app(settings, ollama=fake.client(), google=FakeGoogle(), start_background=False)
    c = TestClient(app)
    key = (tmp_path / "ADMIN_KEY.txt").read_text().split()[0]
    return c, key, fake, app


@pytest.fixture
def authed(app_client):
    c, key, fake, app = app_client
    assert c.post("/api/auth/login", json={"key": key}).status_code == 200
    c.headers.update({"X-Requested-With": "pa"})
    return c, fake, app
