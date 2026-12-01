"""Event create/update/cancel/complete. Every change = validate + write + history + reminder
resync (+ mark for calendar push) in ONE transaction."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import prefs
from app.models import CATEGORIES, PRIORITIES, RECURRENCES, Event, EventHistory
from app.services import reminders
from app.services.errors import NotFound, ValidationError
from app.services.schedule import Occurrence, conflicts, occurrences
from app.timeutil import utcnow


@dataclass
class EventInput:
    title: str
    start_utc: datetime
    end_utc: datetime
    description: str = ""
    location: str = ""
    category: str = "general"
    priority: str = "normal"
    recurrence: str = "none"
    recurrence_until: date | None = None
    reminder_offsets: str | None = None
    all_day: bool = False


@dataclass
class SaveResult:
    event: Event
    created: bool
    conflicts: list[Occurrence] = field(default_factory=list)


def parse_offsets(raw: str) -> str:
    vals = set()
    for p in str(raw or "").replace(" ", "").split(","):
        if not p:
            continue
        if not p.isdigit() or int(p) > 7 * 24 * 60:
            raise ValidationError("Reminder offsets are whole minutes between 0 and 10080.")
        vals.add(int(p))
    return ",".join(str(v) for v in sorted(vals))


def validate(inp: EventInput) -> None:
    t = (inp.title or "").strip()
    if not t:
        raise ValidationError("An event needs a title.")
    if len(t) > 200:
        raise ValidationError("Title too long (max 200).")
    if inp.end_utc <= inp.start_utc:
        raise ValidationError("End must be after start.")
    if inp.end_utc - inp.start_utc > timedelta(days=14):
        raise ValidationError("Events longer than 14 days aren't supported.")
    for name, val, allowed in (("category", inp.category, CATEGORIES), ("priority", inp.priority, PRIORITIES),
                               ("recurrence", inp.recurrence, RECURRENCES)):
        if val not in allowed:
            raise ValidationError(f"{name} must be one of: {', '.join(allowed)}")


def to_dict(ev: Event) -> dict:
    return {"id": ev.id, "title": ev.title, "description": ev.description, "location": ev.location,
            "start_utc": ev.start_utc.isoformat(), "end_utc": ev.end_utc.isoformat(), "all_day": ev.all_day,
            "timezone": ev.timezone, "category": ev.category, "priority": ev.priority,
            "recurrence": ev.recurrence,
            "recurrence_until": ev.recurrence_until.isoformat() if ev.recurrence_until else None,
            "reminder_offsets": ev.reminder_offsets, "status": ev.status, "version": ev.version,
            "source": ev.source, "provider": ev.provider, "external_calendar_id": ev.external_calendar_id,
            "external_event_id": ev.external_event_id, "sync_state": ev.sync_state, "sync_error": ev.sync_error,
            "last_synced_at": ev.last_synced_at.isoformat() if ev.last_synced_at else None,
            "created_at": ev.created_at.isoformat() if ev.created_at else None,
            "updated_at": ev.updated_at.isoformat() if ev.updated_at else None}


def _history(s: Session, ev: Event, action: str, actor: str) -> None:
    s.add(EventHistory(event_id=ev.id, action=action, actor=actor, snapshot=json.dumps(to_dict(ev))))


def get(s: Session, event_id: int) -> Event:
    ev = s.get(Event, event_id)
    if ev is None:
        raise NotFound(f"No event #{event_id}.")
    return ev


def _mark_for_push(s: Session, ev: Event) -> None:
    p = prefs(s)
    if ev.provider == "google":
        ev.sync_state = "pending_push"
    elif p.google_sync_enabled and ev.source != "google":
        ev.provider = "google"
        ev.external_calendar_id = p.google_default_calendar
        ev.sync_state = "pending_push"


def create(s: Session, inp: EventInput, *, actor: str = "user", source: str = "local",
           now: datetime | None = None, horizon_days: int = 8, push: bool = True) -> SaveResult:
    validate(inp)
    p = prefs(s)
    title = inp.title.strip()
    dup = s.scalar(select(Event).where(Event.status == "scheduled", func.lower(Event.title) == title.lower(),
                                       Event.start_utc == inp.start_utc, Event.end_utc == inp.end_utc))
    if dup is not None:  # idempotent: same title + same time = same event
        return SaveResult(dup, created=False)
    ev = Event(title=title, description=inp.description.strip(), location=inp.location.strip()[:200],
               start_utc=inp.start_utc, end_utc=inp.end_utc, all_day=inp.all_day, timezone=p.timezone,
               category=inp.category, priority=inp.priority, recurrence=inp.recurrence,
               recurrence_until=inp.recurrence_until,
               reminder_offsets=parse_offsets(inp.reminder_offsets if inp.reminder_offsets is not None
                                              else p.default_reminders),
               source=source, status="scheduled", version=1)
    s.add(ev)
    s.flush()
    if push:
        _mark_for_push(s, ev)
    found = [] if ev.all_day else conflicts(s, ev.start_utc, ev.end_utc, exclude_id=ev.id)
    _history(s, ev, "create", actor)
    reminders.sync_event(s, ev, now or utcnow(), horizon_days)
    return SaveResult(ev, True, found)


EDITABLE = {"title", "description", "location", "start_utc", "end_utc", "category", "priority",
            "recurrence", "recurrence_until", "reminder_offsets", "all_day"}


def update(s: Session, event_id: int, changes: dict, *, actor: str = "user", now: datetime | None = None,
           horizon_days: int = 8, push: bool = True) -> SaveResult:
    ev = get(s, event_id)
    if ev.status != "scheduled":
        raise ValidationError(f"Event #{ev.id} is {ev.status} and can't be edited.")
    bad = set(changes) - EDITABLE
    if bad:
        raise ValidationError(f"Can't change: {', '.join(sorted(bad))}")
    merged = EventInput(
        title=changes.get("title", ev.title), start_utc=changes.get("start_utc", ev.start_utc),
        end_utc=changes.get("end_utc", ev.end_utc), description=changes.get("description", ev.description),
        location=changes.get("location", ev.location), category=changes.get("category", ev.category),
        priority=changes.get("priority", ev.priority), recurrence=changes.get("recurrence", ev.recurrence),
        recurrence_until=changes.get("recurrence_until", ev.recurrence_until),
        reminder_offsets=changes.get("reminder_offsets", ev.reminder_offsets),
        all_day=changes.get("all_day", ev.all_day))
    if "start_utc" in changes and "end_utc" not in changes:  # moving keeps the duration
        merged.end_utc = merged.start_utc + (ev.end_utc - ev.start_utc)
    validate(merged)
    for k in ("description", "location", "start_utc", "end_utc", "category", "priority",
              "recurrence", "recurrence_until", "all_day"):
        setattr(ev, k, getattr(merged, k))
    ev.title = merged.title.strip()
    ev.reminder_offsets = parse_offsets(merged.reminder_offsets)
    ev.version += 1
    if push:
        _mark_for_push(s, ev)
    s.flush()
    found = [] if ev.all_day else conflicts(s, ev.start_utc, ev.end_utc, exclude_id=ev.id)
    _history(s, ev, "update", actor)
    reminders.sync_event(s, ev, now or utcnow(), horizon_days)
    return SaveResult(ev, False, found)


def cancel(s: Session, event_id: int, *, actor: str = "user", push: bool = True) -> Event:
    ev = get(s, event_id)
    if ev.status == "cancelled":
        return ev
    ev.status = "cancelled"
    ev.version += 1
    if push and ev.provider == "google" and ev.external_event_id:
        ev.sync_state = "pending_delete"
    _history(s, ev, "cancel", actor)
    reminders.cancel_for(s, "event", ev.id)
    return ev


def complete(s: Session, event_id: int, *, actor: str = "user") -> Event:
    ev = get(s, event_id)
    if ev.status == "cancelled":
        raise ValidationError("That event was cancelled.")
    if ev.recurrence != "none":
        raise ValidationError("Recurring events can't be marked done as a whole.")
    if ev.status != "done":
        ev.status = "done"
        ev.version += 1
        _history(s, ev, "done", actor)
        reminders.cancel_for(s, "event", ev.id)
    return ev


def search(s: Session, text: str) -> list[Event]:
    return list(s.scalars(select(Event).where(Event.status == "scheduled",
                                              func.lower(Event.title).contains(text.strip().lower()))
                          .order_by(Event.start_utc)))


def next_occurrence(ev: Event, now: datetime) -> Occurrence | None:
    occ = occurrences(ev, now - timedelta(hours=2), now + timedelta(days=60))
    return occ[0] if occ else None
