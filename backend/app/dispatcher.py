"""Background loop: keep reminders reconciled and turn due ones into notifications.

The web dashboard and the Android app read `notifications`. Wake-up alarms ring natively on
the phone from its own local copy, so they do not depend on this loop (or on Ollama).
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.db import Database, prefs
from app.models import Event, Notification, Reminder, Task
from app.services import briefing, reminders
from app.timeutil import fmt_time, utcnow

log = logging.getLogger(__name__)


@dataclass
class TickReport:
    sent: int = 0
    stale: int = 0
    missed: int = 0
    added: int = 0
    cancelled: int = 0


def render(s, r: Reminder, now: datetime) -> tuple[str, str]:
    tz = prefs(s).timezone
    if r.kind == "event":
        ev = s.get(Event, r.ref_id)
        mins = int(r.message or 0)
        when = "now" if mins == 0 else f"in {mins} min" if mins < 60 else f"in {mins // 60} h {mins % 60} min".replace(" 0 min", "")
        return f"{ev.title} {when}", f"Starts at {fmt_time(r.occurrence_utc, tz)}."
    if r.kind == "task":
        t = s.get(Task, r.ref_id)
        return f"Due soon: {t.title}", f"Due at {fmt_time(r.occurrence_utc, tz)}."
    if r.kind == "alarm":
        return f"⏰ {r.message or 'Wake up'}", "Backup notification - your phone should be ringing."
    if r.kind == "bedtime":
        return "🌙 Time for bed", f"To get {prefs(s).min_sleep_hours:g} h sleep before your {fmt_time(r.occurrence_utc, tz)} alarm."
    if r.kind == "briefing":
        return briefing.morning(s, now)
    if r.kind == "review":
        return briefing.evening(s, now)
    return "Reminder", r.message


def tick(db: Database, now: datetime | None = None, horizon_days: int = 8, grace_minutes: int = 180) -> TickReport:
    now = now or utcnow()
    rep = TickReport()
    with db.session() as s:
        rep.added, rep.cancelled = reminders.reconcile_all(s, now, horizon_days)
    with db.session() as s:
        ids = [r.id for r in reminders.due(s, now)]
    for rid in ids:
        with db.session() as s:
            r = s.get(Reminder, rid)
            if r is None or r.status != "pending":
                continue
            if not reminders.still_valid(s, r):
                r.status, rep.stale = "cancelled", rep.stale + 1
                continue
            if now - r.fire_at_utc > timedelta(minutes=grace_minutes):
                r.status, rep.missed = "missed", rep.missed + 1
                continue
            title, body = render(s, r, now)
            s.add(Notification(kind=r.kind, title=title[:200], body=body))
            r.status, r.sent_at = "sent", now
            rep.sent += 1
    return rep


async def run_forever(db: Database, interval: int, horizon_days: int, after_tick=None) -> None:
    while True:
        try:
            rep = await asyncio.to_thread(tick, db, None, horizon_days)
            if rep.sent or rep.stale or rep.missed:
                log.info("dispatcher: %s", rep)
            if after_tick:
                await after_tick()
        except Exception:
            log.exception("dispatcher tick failed")
        await asyncio.sleep(interval)
