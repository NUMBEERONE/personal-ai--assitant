"""Two-way sync between local events and a CalendarProvider (Google first).

State per event: provider, external_calendar_id, external_event_id, external_etag,
last_synced_at, sync_state (local_only | pending_push | synced | pending_delete | conflict | error).

Pull (remote -> local), for a window of -7 .. +60 days:
  new remote event            -> create local copy (or link an identical unlinked local event)
  remote changed (etag)       -> update local, unless local also changed -> conflict (user decides)
  remote cancelled/deleted    -> cancel local, unless local changed -> conflict
Push (local -> remote): pending_push -> upsert (deterministic id => retries never duplicate),
pending_delete -> delete.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.calendars.base import CalendarProvider, ExternalEvent
from app.db import prefs
from app.models import CalendarLink, Event
from app.services import events
from app.services.events import EventInput
from app.timeutil import from_utc_naive

log = logging.getLogger(__name__)
WINDOW_PAST = timedelta(days=7)
WINDOW_FUTURE = timedelta(days=60)
RRULE = {"daily": "RRULE:FREQ=DAILY", "weekdays": "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "weekly": "RRULE:FREQ=WEEKLY"}


@dataclass
class SyncReport:
    created: int = 0
    updated: int = 0
    cancelled: int = 0
    pushed: int = 0
    deleted_remote: int = 0
    conflicts: int = 0
    errors: list[str] = field(default_factory=list)


def stable_remote_id(ev: Event) -> str:
    """Google accepts client ids of base32hex chars (0-9, a-v). Same local event -> same id."""
    return "pa" + hashlib.sha1(f"{ev.id}:{ev.created_at.isoformat()}".encode()).hexdigest()[:30]


def to_body(ev: Event) -> dict:
    if ev.all_day:
        start = {"date": ev.start_utc.date().isoformat()}
        end = {"date": ev.end_utc.date().isoformat()}
    else:
        start = {"dateTime": from_utc_naive(ev.start_utc, ev.timezone).isoformat(), "timeZone": ev.timezone}
        end = {"dateTime": from_utc_naive(ev.end_utc, ev.timezone).isoformat(), "timeZone": ev.timezone}
    body = {"summary": ev.title, "description": ev.description, "location": ev.location, "start": start, "end": end,
            "reminders": {"useDefault": False, "overrides": [
                {"method": "popup", "minutes": int(m)} for m in ev.reminder_offsets.split(",") if m.strip()][:5]}}
    if ev.recurrence in RRULE:
        rule = RRULE[ev.recurrence]
        if ev.recurrence_until:
            rule += f";UNTIL={ev.recurrence_until.strftime('%Y%m%d')}T235959Z"
        body["recurrence"] = [rule]
    return body


def _locally_changed(ev: Event) -> bool:
    return ev.sync_state in ("pending_push", "pending_delete")


def pull(s: Session, provider: CalendarProvider, link: CalendarLink, now: datetime, rep: SyncReport) -> None:
    remote = provider.list_events(link.calendar_id, now - WINDOW_PAST, now + WINDOW_FUTURE)
    for r in remote:
        local = s.scalar(select(Event).where(Event.provider == provider.name,
                                             Event.external_calendar_id == link.calendar_id,
                                             Event.external_event_id == r.id))
        if r.status == "cancelled":
            if local and local.status == "scheduled":
                if _locally_changed(local):
                    _conflict(local, "Deleted in Google but changed here.", rep)
                else:
                    events.cancel(s, local.id, actor="sync", push=False)
                    local.sync_state, local.last_synced_at = "synced", now
                    rep.cancelled += 1
            continue
        if r.end_utc <= r.start_utc:
            continue
        if local is None:
            twin = s.scalar(select(Event).where(Event.external_event_id.is_(None), Event.status == "scheduled",
                                                func.lower(Event.title) == r.title.lower(),
                                                Event.start_utc == r.start_utc))
            if twin:  # same event already exists locally: link instead of duplicating
                local = twin
            else:
                res = events.create(s, EventInput(r.title[:200], r.start_utc, r.end_utc, description=r.description[:2000],
                                                  location=r.location[:200], all_day=r.all_day),
                                    actor="sync", source=provider.name, now=now, push=False)
                local = res.event
                rep.created += 1
            local.provider, local.external_calendar_id, local.external_event_id = provider.name, link.calendar_id, r.id
            local.external_etag, local.sync_state, local.last_synced_at = r.etag, "synced", now
            continue
        if local.external_etag == r.etag:
            continue
        if _locally_changed(local):
            _conflict(local, "Changed both here and in Google.", rep)
            continue
        changes = {"title": r.title[:200], "start_utc": r.start_utc, "end_utc": r.end_utc,
                   "description": r.description[:2000], "location": r.location[:200], "all_day": r.all_day}
        if local.status == "scheduled":
            events.update(s, local.id, changes, actor="sync", now=now, push=False)
            rep.updated += 1
        local.external_etag, local.sync_state, local.last_synced_at = r.etag, "synced", now
    link.last_synced_at, link.last_error = now, ""


def _conflict(ev: Event, why: str, rep: SyncReport) -> None:
    if ev.sync_state != "conflict":
        rep.conflicts += 1
    ev.sync_state, ev.sync_error = "conflict", why


def push(s: Session, provider: CalendarProvider, now: datetime, rep: SyncReport) -> None:
    for ev in s.scalars(select(Event).where(Event.provider == provider.name,
                                            Event.sync_state.in_(("pending_push", "pending_delete")))):
        cal = ev.external_calendar_id or prefs(s).google_default_calendar
        try:
            if ev.sync_state == "pending_delete" or ev.status == "cancelled":
                if ev.external_event_id:
                    provider.delete_event(cal, ev.external_event_id)
                    rep.deleted_remote += 1
                ev.sync_state = "synced"
            else:
                r = provider.upsert_event(cal, ev.external_event_id, to_body(ev), stable_remote_id(ev))
                ev.external_calendar_id, ev.external_event_id, ev.external_etag = cal, r.id, r.etag
                ev.sync_state = "synced"
                rep.pushed += 1
            ev.last_synced_at, ev.sync_error = now, ""
        except Exception as exc:  # keep going; the event stays pending and is retried next round
            ev.sync_state = "pending_push" if ev.status == "scheduled" else "pending_delete"
            ev.sync_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            rep.errors.append(f"#{ev.id}: {ev.sync_error}")


def sync_all(s: Session, provider: CalendarProvider, now: datetime) -> SyncReport:
    rep = SyncReport()
    push(s, provider, now, rep)  # push first so our own changes aren't seen as remote conflicts
    for link in s.scalars(select(CalendarLink).where(CalendarLink.provider == provider.name,
                                                     CalendarLink.import_enabled.is_(True))):
        try:
            pull(s, provider, link, now, rep)
        except Exception as exc:
            link.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            rep.errors.append(f"{link.calendar_id}: {link.last_error}")
    return rep


def resolve_conflict(s: Session, provider: CalendarProvider, event_id: int, keep: str, now: datetime) -> Event:
    ev = events.get(s, event_id)
    if ev.sync_state != "conflict":
        return ev
    if keep == "local":
        ev.sync_state, ev.sync_error = ("pending_delete" if ev.status == "cancelled" else "pending_push"), ""
        rep = SyncReport()
        push(s, provider, now, rep)
    elif keep == "remote":
        remote = {r.id: r for r in provider.list_events(ev.external_calendar_id, now - WINDOW_PAST, now + WINDOW_FUTURE)}
        r = remote.get(ev.external_event_id)
        ev.sync_state = "synced"
        if r is None or r.status == "cancelled":
            if ev.status == "scheduled":
                events.cancel(s, ev.id, actor="sync", push=False)
        else:
            if ev.status != "scheduled":
                ev.status = "scheduled"
            events.update(s, ev.id, {"title": r.title, "start_utc": r.start_utc, "end_utc": r.end_utc,
                                     "description": r.description, "location": r.location}, actor="sync", now=now, push=False)
            ev.external_etag = r.etag
        ev.sync_state, ev.sync_error, ev.last_synced_at = "synced", "", now
    else:
        raise ValueError("keep must be 'local' or 'remote'")
    return ev
