"""Reminder engine (database-backed), adapted from the Telegram bot.

Each notification moment is a `reminders` row with a unique dedupe_key that includes the
source's version. Reconcile = compute wanted keys in a rolling horizon, insert missing, cancel
pending future rows no longer wanted. Edits bump the version -> old reminders cancelled.
Past-due rows are left for the dispatcher, which re-checks validity before delivering.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import prefs
from app.models import Alarm, Event, Reminder, Task
from app.services.schedule import occurrences
from app.timeutil import from_utc_naive, local_to_utc


@dataclass(frozen=True)
class Wanted:
    key: str
    kind: str
    ref_id: int | None
    ref_version: int | None
    occurrence_utc: datetime | None
    fire_at_utc: datetime
    message: str = ""


def _reconcile(s: Session, kinds: tuple[str, ...], ref_id: int | None, wanted: list[Wanted], now: datetime):
    q = select(Reminder).where(Reminder.kind.in_(kinds), Reminder.status == "pending")
    q = q.where(Reminder.ref_id == ref_id) if ref_id is not None else q.where(Reminder.ref_id.is_(None))
    pending = list(s.scalars(q))
    keys = {w.key for w in wanted}
    cancelled = 0
    for r in pending:
        if r.fire_at_utc >= now and r.dedupe_key not in keys:
            r.status = "cancelled"
            cancelled += 1
    existing = set(s.scalars(select(Reminder.dedupe_key).where(Reminder.dedupe_key.in_(keys)))) if keys else set()
    added = 0
    for w in wanted:
        if w.key in existing or w.fire_at_utc < now:
            continue
        s.add(Reminder(kind=w.kind, ref_id=w.ref_id, ref_version=w.ref_version, occurrence_utc=w.occurrence_utc,
                       fire_at_utc=w.fire_at_utc, dedupe_key=w.key, message=w.message))
        added += 1
    s.flush()
    return added, cancelled


def cancel_for(s: Session, kind: str, ref_id: int) -> int:
    kinds = ("alarm", "bedtime") if kind == "alarm" else (kind,)
    res = s.execute(update(Reminder).where(Reminder.kind.in_(kinds), Reminder.ref_id == ref_id,
                                           Reminder.status == "pending").values(status="cancelled"))
    return res.rowcount or 0


def _offsets(raw: str) -> list[int]:
    return [int(x) for x in (raw or "").split(",") if x.strip().isdigit()]


def sync_event(s: Session, ev: Event, now: datetime, horizon_days: int = 8):
    wanted = []
    if ev.status == "scheduled" and not ev.all_day:
        for o in occurrences(ev, now, now + timedelta(days=horizon_days)):
            for off in _offsets(ev.reminder_offsets):
                wanted.append(Wanted(f"event:{ev.id}:v{ev.version}:{o.start_utc.isoformat()}:{off}", "event",
                                     ev.id, ev.version, o.start_utc, o.start_utc - timedelta(minutes=off), str(off)))
    return _reconcile(s, ("event",), ev.id, wanted, now)


def sync_task(s: Session, t: Task, now: datetime):
    wanted = []
    if t.status == "open" and t.due_utc:
        v = int(t.updated_at.timestamp()) if t.updated_at else 0
        for off in (24 * 60, 60):
            wanted.append(Wanted(f"task:{t.id}:{v}:{off}", "task", t.id, v, t.due_utc,
                                 t.due_utc - timedelta(minutes=off), str(off)))
    return _reconcile(s, ("task",), t.id, wanted, now)


def alarm_rings(al: Alarm, tz: str, now: datetime, horizon_days: int) -> list[datetime]:
    if not al.enabled:
        return []
    hh, mm = (int(x) for x in al.time_local.split(":"))
    end = now + timedelta(days=horizon_days)
    if al.one_time_date:
        at = local_to_utc(al.one_time_date, time(hh, mm), tz)
        return [at] if now <= at < end else []
    days = {int(d) for d in al.days.split(",") if d.strip().isdigit()}
    start = from_utc_naive(now, tz).date()
    out = []
    for i in range(horizon_days + 1):
        d = start + timedelta(days=i)
        if d.weekday() in days:
            at = local_to_utc(d, time(hh, mm), tz)
            if now <= at < end:
                out.append(at)
    return out


def sync_alarm(s: Session, al: Alarm, now: datetime, horizon_days: int = 8):
    """Server-side companions of an alarm: a bedtime nudge and a fallback notification at ring
    time. The *real* alarm rings natively on the phone; this is only a backup."""
    p = prefs(s)
    wanted = []
    for at in alarm_rings(al, p.timezone, now, horizon_days):
        wanted.append(Wanted(f"alarm:{al.id}:v{al.version}:{at.isoformat()}", "alarm", al.id, al.version, at, at,
                             al.label))
        bed = at - timedelta(hours=p.min_sleep_hours)
        wanted.append(Wanted(f"bedtime:{al.id}:v{al.version}:{at.isoformat()}:{p.min_sleep_hours}", "bedtime",
                             al.id, al.version, at, bed, al.label))
    return _reconcile(s, ("alarm", "bedtime"), al.id, wanted, now)


def sync_daily(s: Session, now: datetime):
    p = prefs(s)
    today = from_utc_naive(now, p.timezone).date()
    out = [0, 0]
    for kind, enabled, hhmm in (("briefing", p.briefing_enabled, p.briefing_time),
                                ("review", p.evening_review_enabled, p.evening_review_time)):
        wanted = []
        if enabled:
            h, m = (int(x) for x in hhmm.split(":"))
            for d in (today, today + timedelta(days=1)):
                at = local_to_utc(d, time(h, m), p.timezone)
                wanted.append(Wanted(f"{kind}:{d.isoformat()}:{hhmm}:{p.timezone}", kind, None, None, at, at))
        a, c = _reconcile(s, (kind,), None, wanted, now)
        out[0] += a
        out[1] += c
    return tuple(out)


def reconcile_all(s: Session, now: datetime, horizon_days: int = 8):
    added = cancelled = 0
    for ev in s.scalars(select(Event)):
        a, c = sync_event(s, ev, now, horizon_days) if ev.status == "scheduled" else (0, cancel_for(s, "event", ev.id))
        added, cancelled = added + a, cancelled + c
    for t in s.scalars(select(Task)):
        a, c = sync_task(s, t, now)
        added, cancelled = added + a, cancelled + c
    for al in s.scalars(select(Alarm)):
        a, c = sync_alarm(s, al, now, horizon_days)
        added, cancelled = added + a, cancelled + c
    a, c = sync_daily(s, now)
    return added + a, cancelled + c


def due(s: Session, now: datetime) -> list[Reminder]:
    return list(s.scalars(select(Reminder).where(Reminder.status == "pending", Reminder.fire_at_utc <= now)
                          .order_by(Reminder.fire_at_utc).limit(200)))


def still_valid(s: Session, r: Reminder) -> bool:
    if r.kind == "event":
        ev = s.get(Event, r.ref_id)
        return ev is not None and ev.status == "scheduled" and ev.version == r.ref_version
    if r.kind in ("alarm", "bedtime"):
        al = s.get(Alarm, r.ref_id)
        return al is not None and al.enabled and al.version == r.ref_version
    if r.kind == "task":
        t = s.get(Task, r.ref_id)
        return t is not None and t.status == "open"
    return True
