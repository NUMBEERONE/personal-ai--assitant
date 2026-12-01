"""Alarms (rung natively by the Android app) and deterministic wake-up planning."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import prefs
from app.models import Alarm
from app.services import reminders
from app.services.errors import NotFound, ValidationError
from app.services.schedule import day
from app.timeutil import from_utc_naive, local_to_utc, utcnow

HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ANCHOR_CATEGORIES = {"college", "work", "exam", "meeting"}  # things you must physically be ready for


def parse_days(raw: str) -> str:
    raw = (raw or "").strip().lower()
    if re.fullmatch(r"[0-6](,[0-6])*", raw):
        return ",".join(sorted(set(raw.split(","))))
    presets = {"daily": range(7), "everyday": range(7), "weekdays": range(5), "weekends": (5, 6)}
    if raw in presets:
        return ",".join(str(i) for i in presets[raw])
    out = set()
    for p in re.split(r"[,\s]+", raw):
        if p:
            if p[:3] not in WEEKDAYS:
                raise ValidationError(f"Unknown day '{p}'.")
            out.add(WEEKDAYS.index(p[:3]))
    if not out:
        raise ValidationError("Pick at least one day.")
    return ",".join(str(i) for i in sorted(out))


def to_dict(a: Alarm) -> dict:
    return {"id": a.id, "label": a.label, "time_local": a.time_local,
            "one_time_date": a.one_time_date.isoformat() if a.one_time_date else None,
            "days": a.days, "enabled": a.enabled, "event_id": a.event_id, "sound": a.sound,
            "snooze_minutes": a.snooze_minutes, "version": a.version}


def create(s: Session, time_local: str, *, one_time_date: date | None = None, days: str = "",
           label: str = "Wake up", event_id: int | None = None, now: datetime | None = None,
           horizon_days: int = 8) -> tuple[Alarm, bool]:
    if not HHMM.match(time_local or ""):
        raise ValidationError("Alarm time must be HH:MM (24h).")
    if bool(one_time_date) == bool(days):
        raise ValidationError("An alarm is either one-time (date) or repeating (days).")
    days = parse_days(days) if days else ""
    q = select(Alarm).where(Alarm.enabled.is_(True), Alarm.time_local == time_local, Alarm.days == days)
    q = q.where(Alarm.one_time_date == one_time_date) if one_time_date else q.where(Alarm.one_time_date.is_(None))
    dup = s.scalar(q)
    if dup:
        return dup, False
    p = prefs(s)
    a = Alarm(label=(label or "Wake up").strip()[:120], time_local=time_local, one_time_date=one_time_date,
              days=days, event_id=event_id, sound=p.alarm_sound)
    s.add(a)
    s.flush()
    reminders.sync_alarm(s, a, now or utcnow(), horizon_days)
    return a, True


def get(s: Session, alarm_id: int) -> Alarm:
    a = s.get(Alarm, alarm_id)
    if not a:
        raise NotFound(f"No alarm #{alarm_id}.")
    return a


def update(s: Session, alarm_id: int, changes: dict, now: datetime | None = None, horizon_days: int = 8) -> Alarm:
    a = get(s, alarm_id)
    if "time_local" in changes:
        if not HHMM.match(changes["time_local"] or ""):
            raise ValidationError("Alarm time must be HH:MM (24h).")
        a.time_local = changes["time_local"]
    if changes.get("days"):
        a.days, a.one_time_date = parse_days(changes["days"]), None
    if changes.get("one_time_date"):
        a.one_time_date, a.days = changes["one_time_date"], ""
    if "label" in changes:
        a.label = (changes["label"] or a.label).strip()[:120]
    if "enabled" in changes:
        a.enabled = bool(changes["enabled"])
    if "sound" in changes:
        if not re.fullmatch(r"[\w\- ]{1,40}", changes["sound"] or ""):
            raise ValidationError("Invalid sound name.")
        a.sound = changes["sound"]
    if "snooze_minutes" in changes:
        v = changes["snooze_minutes"]
        if v is not None and not 1 <= int(v) <= 60:
            raise ValidationError("Snooze must be 1-60 minutes.")
        a.snooze_minutes = v
    a.version += 1
    s.flush()
    reminders.sync_alarm(s, a, now or utcnow(), horizon_days)
    return a


def delete(s: Session, alarm_id: int) -> None:
    a = get(s, alarm_id)
    reminders.cancel_for(s, "alarm", a.id)
    s.delete(a)


def all_alarms(s: Session) -> list[Alarm]:
    return list(s.scalars(select(Alarm).order_by(Alarm.enabled.desc(), Alarm.time_local)))


# ----------------------------------------------------------------- wake-up planning
@dataclass
class WakePlan:
    day: date
    wake_time: str | None
    bedtime: str | None
    anchor: dict | None
    steps: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    existing_alarm: dict | None = None

    def as_dict(self) -> dict:
        return {"day": self.day.isoformat(), "wake_time": self.wake_time, "bedtime": self.bedtime,
                "anchor": self.anchor, "steps": self.steps, "warnings": self.warnings,
                "existing_alarm": self.existing_alarm}


def _hm(s_: str) -> time:
    h, m = (int(x) for x in s_.split(":"))
    return time(h, m)


@dataclass
class _Anchor:
    event_id: int | None
    title: str
    start_utc: datetime
    category: str


def plan_wake(s: Session, d: date, now: datetime | None = None,
              extra: list[tuple[str, datetime, str]] | None = None) -> WakePlan:
    """Recommend a wake-up time for local day `d`. Pure arithmetic over the stored schedule.
    `extra` = not-yet-saved (title, start_utc, category) items, e.g. an event the assistant is
    proposing in the same message."""
    now = now or utcnow()
    p = prefs(s)
    tz = p.timezone
    weekend = d.weekday() >= 5
    preferred = _hm(p.weekend_wake if weekend else p.weekday_wake)
    plan = WakePlan(day=d, wake_time=None, bedtime=None, anchor=None)

    items = [_Anchor(o.event.id, o.event.title, o.start_utc, o.event.category)
             for o in day(s, d, tz, include_done=False) if not o.event.all_day and o.event.category != "sleep"]
    for title, start_utc, cat in extra or []:
        if from_utc_naive(start_utc, tz).date() == d:
            items.append(_Anchor(None, title, start_utc, cat))
    items.sort(key=lambda a: a.start_utc)
    anchors = [a for a in items if a.category in ANCHOR_CATEGORIES] or items
    if anchors:
        first = anchors[0]
        start_local = from_utc_naive(first.start_utc, tz)
        plan.anchor = {"event_id": first.event_id, "title": first.title,
                       "start": start_local.strftime("%H:%M"), "category": first.category}
        travel = p.travel_minutes if first.category in ANCHOR_CATEGORIES else 0
        latest = start_local - timedelta(minutes=p.prep_minutes + travel)
        plan.steps.append(f"First commitment: {first.title} at {start_local.strftime('%H:%M')}.")
        plan.steps.append(f"Minus {p.prep_minutes} min getting ready"
                          + (f" and {travel} min travel" if travel else "") + f" = latest wake-up {latest.strftime('%H:%M')}.")
        if latest.date() < d:
            wake_dt = datetime.combine(d, time(0, 0))
            plan.warnings.append("Your first event is so early that the latest wake-up falls before midnight.")
        elif preferred <= latest.time():
            wake_dt = datetime.combine(d, preferred)
            plan.steps.append(f"Your usual {'weekend' if weekend else 'weekday'} wake-up "
                              f"{preferred.strftime('%H:%M')} is early enough, so keep it.")
        else:
            wake_dt = datetime.combine(d, latest.time())
            plan.steps.append(f"Your usual wake-up {preferred.strftime('%H:%M')} would be too late, "
                              f"so wake at {latest.strftime('%H:%M')}.")
    else:
        wake_dt = datetime.combine(d, preferred)
        plan.steps.append(f"Nothing scheduled that day: use your usual wake-up {preferred.strftime('%H:%M')}.")

    plan.wake_time = wake_dt.strftime("%H:%M")
    bed = wake_dt - timedelta(hours=p.min_sleep_hours)
    plan.bedtime = bed.strftime("%H:%M")
    plan.steps.append(f"For {p.min_sleep_hours:g} h of sleep, be in bed by {plan.bedtime}"
                      f"{' the night before' if bed.date() < d else ''}.")
    bed_utc = local_to_utc(bed.date(), bed.time(), tz)
    if bed_utc < now:
        plan.warnings.append("That bedtime has already passed - you'll get less sleep than your minimum.")
    for a in all_alarms(s):
        if a.enabled and ((a.one_time_date == d) or (not a.one_time_date and str(d.weekday()) in a.days.split(","))):
            plan.existing_alarm = to_dict(a)
            if a.time_local != plan.wake_time:
                plan.warnings.append(f"Your current alarm #{a.id} is set for {a.time_local}; "
                                     f"the recommendation is {plan.wake_time}. Nothing is changed unless you apply it.")
            break
    return plan


def apply_wake_plan(s: Session, plan: WakePlan, now: datetime | None = None, horizon_days: int = 8) -> Alarm:
    """Explicit user action: create a one-time alarm for that day, or move that day's one-time alarm."""
    if not plan.wake_time:
        raise ValidationError("No wake-up time to apply.")
    label = f"Wake up for {plan.anchor['title']}" if plan.anchor else "Wake up"
    existing = s.scalar(select(Alarm).where(Alarm.one_time_date == plan.day, Alarm.enabled.is_(True)))
    if existing:
        return update(s, existing.id, {"time_local": plan.wake_time, "label": label}, now, horizon_days)
    a, _ = create(s, plan.wake_time, one_time_date=plan.day, label=label,
                  event_id=plan.anchor["event_id"] if plan.anchor else None, now=now, horizon_days=horizon_days)
    return a
