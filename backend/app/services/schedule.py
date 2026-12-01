"""Occurrences of (recurring) events and conflict detection. Deterministic - no LLM involved."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Event
from app.timeutil import day_bounds_utc, from_utc_naive, local_to_utc


@dataclass(frozen=True)
class Occurrence:
    event: Event
    start_utc: datetime
    end_utc: datetime


def _matches(rec: str, base: date, d: date) -> bool:
    if d < base:
        return False
    return {"daily": True, "weekdays": d.weekday() < 5, "weekly": d.weekday() == base.weekday()}.get(rec, d == base)


def occurrences(ev: Event, start_utc: datetime, end_utc: datetime) -> list[Occurrence]:
    dur = ev.end_utc - ev.start_utc
    if ev.recurrence in (None, "", "none"):
        return [Occurrence(ev, ev.start_utc, ev.end_utc)] if (start_utc <= ev.start_utc < end_utc
                                                              or ev.start_utc < start_utc < ev.end_utc) else []
    base = from_utc_naive(ev.start_utc, ev.timezone)
    base_date, wall = base.date(), base.time().replace(tzinfo=None)
    d = max(from_utc_naive(start_utc, ev.timezone).date() - timedelta(days=1), base_date)
    last = from_utc_naive(end_utc, ev.timezone).date() + timedelta(days=1)
    out = []
    while d <= last:
        if ev.recurrence_until and d > ev.recurrence_until:
            break
        if _matches(ev.recurrence, base_date, d):
            s = local_to_utc(d, wall, ev.timezone)
            if start_utc <= s < end_utc:
                out.append(Occurrence(ev, s, s + dur))
        d += timedelta(days=1)
    return out


def between(s: Session, start_utc: datetime, end_utc: datetime, include_done: bool = False) -> list[Occurrence]:
    statuses = ("scheduled", "done") if include_done else ("scheduled",)
    out: list[Occurrence] = []
    for ev in s.scalars(select(Event).where(Event.status.in_(statuses))):
        out.extend(occurrences(ev, start_utc, end_utc))
    return sorted(out, key=lambda o: (o.start_utc, o.event.id))


def day(s: Session, d: date, tz: str, include_done: bool = True) -> list[Occurrence]:
    a, b = day_bounds_utc(d, tz)
    return between(s, a, b, include_done)


def conflicts(s: Session, start_utc: datetime, end_utc: datetime, exclude_id: int | None = None) -> list[Occurrence]:
    hits = []
    for o in between(s, start_utc - timedelta(days=1), end_utc + timedelta(days=1)):
        if o.event.id == exclude_id or o.event.all_day:
            continue
        if o.start_utc < end_utc and start_utc < o.end_utc:
            hits.append(o)
    return hits
