"""Morning briefing / evening review / schedule text - built only from stored data (no LLM, no invention)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.db import prefs
from app.services import tasks as task_svc
from app.services.schedule import day
from app.timeutil import from_utc_naive, fmt_time


def day_lines(s: Session, d: date, tz: str, include_done: bool = True) -> list[str]:
    out = []
    for o in day(s, d, tz, include_done):
        ev = o.event
        when = "All day" if ev.all_day else fmt_time(o.start_utc, tz)
        flag = " ❗" if ev.priority == "high" else ""
        done = " ✅" if ev.status == "done" else ""
        out.append(f"{when} — {ev.title}{flag}{done}")
    return out


def morning(s: Session, now: datetime) -> tuple[str, str]:
    p = prefs(s)
    today = from_utc_naive(now, p.timezone).date()
    lines = day_lines(s, today, p.timezone, include_done=False)
    occ = [o for o in day(s, today, p.timezone, include_done=False) if o.start_utc >= now and not o.event.all_day]
    tasks = task_svc.open_tasks(s)
    important = [t for t in tasks if t.priority == "high"]
    body = ["Today's schedule:", *(lines or ["Nothing scheduled."]), ""]
    if occ:
        body.append(f"Your next event, {occ[0].event.title}, starts at {fmt_time(occ[0].start_utc, p.timezone)}.")
    if tasks:
        body.append(f"You have {len(tasks)} open task{'s' if len(tasks) != 1 else ''}"
                    + (f", {len(important)} important." if important else "."))
    return "Good morning!", "\n".join(body)


def evening(s: Session, now: datetime) -> tuple[str, str]:
    p = prefs(s)
    today = from_utc_naive(now, p.timezone).date()
    tomorrow = today + timedelta(days=1)
    done_today = [o for o in day(s, today, p.timezone) if o.event.status == "done"]
    tasks = task_svc.open_tasks(s)
    body = [f"Completed today: {len(done_today)} event(s).",
            f"Open tasks: {len(tasks)}" + (" — " + ", ".join(t.title for t in tasks[:3]) if tasks else ""), "",
            "Tomorrow:", *(day_lines(s, tomorrow, p.timezone, include_done=False) or ["Nothing scheduled."])]
    return "Evening review", "\n".join(body)
