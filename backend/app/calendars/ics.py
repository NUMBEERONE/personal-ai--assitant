"""ICS (iCalendar) import/export. Covers Apple Calendar, Outlook and others for read-only use:
they can import an exported file or subscribe to the private feed URL."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.models import Event
from app.timeutil import from_utc_naive

MAX_EVENTS = 2000


def _esc(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _unesc(text: str) -> str:
    return text.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _fold(line: str) -> str:
    out, cur = [], line
    while len(cur.encode()) > 75:
        cut = 74
        while len(cur[:cut].encode()) > 74:
            cut -= 1
        out.append(cur[:cut])
        cur = " " + cur[cut:]
    out.append(cur)
    return "\r\n".join(out)


def export(evs: list[Event], name: str = "Personal Assistant") -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//personal-ai-assistant//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_esc(name)}"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rr = {"daily": "FREQ=DAILY", "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "weekly": "FREQ=WEEKLY"}
    for ev in evs:
        if ev.status == "cancelled":
            continue
        lines += ["BEGIN:VEVENT", f"UID:pa-{ev.id}@personal-ai-assistant", f"DTSTAMP:{stamp}"]
        if ev.all_day:
            lines += [f"DTSTART;VALUE=DATE:{ev.start_utc.strftime('%Y%m%d')}",
                      f"DTEND;VALUE=DATE:{ev.end_utc.strftime('%Y%m%d')}"]
        else:
            s_ = from_utc_naive(ev.start_utc, ev.timezone)
            e_ = from_utc_naive(ev.end_utc, ev.timezone)
            lines += [f"DTSTART;TZID={ev.timezone}:{s_.strftime('%Y%m%dT%H%M%S')}",
                      f"DTEND;TZID={ev.timezone}:{e_.strftime('%Y%m%dT%H%M%S')}"]
        if ev.recurrence in rr:
            until = f";UNTIL={ev.recurrence_until.strftime('%Y%m%d')}T235959Z" if ev.recurrence_until else ""
            lines.append(f"RRULE:{rr[ev.recurrence]}{until}")
        lines.append(f"SUMMARY:{_esc(ev.title)}")
        if ev.description:
            lines.append(f"DESCRIPTION:{_esc(ev.description)}")
        if ev.location:
            lines.append(f"LOCATION:{_esc(ev.location)}")
        lines.append(f"CATEGORIES:{ev.category.upper()}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def _parse_dt(value: str, params: dict, default_tz: str) -> tuple[datetime, bool]:
    """Returns (naive UTC, all_day)."""
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        d = datetime.strptime(value[:8], "%Y%m%d")
        return d, True
    utc = value.endswith("Z")
    dt = datetime.strptime(value.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    if utc:
        return dt, False
    tzname = params.get("TZID", default_tz).strip('"')
    try:
        tz = ZoneInfo(tzname)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo(default_tz)
    return dt.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None), False


def _duration(value: str) -> timedelta:
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value)
    if not m:
        return timedelta(hours=1)
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return timedelta(days=d, hours=h, minutes=mi, seconds=s)


def parse(text: str, default_tz: str) -> list[dict]:
    """ICS text -> candidate dicts (same shape the document review screen uses)."""
    raw_lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines: list[str] = []
    for l in raw_lines:  # unfold continuation lines
        if l.startswith((" ", "\t")) and lines:
            lines[-1] += l[1:]
        else:
            lines.append(l)
    out, cur = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            out.append(cur)
            cur = None
            if len(out) >= MAX_EVENTS:
                break
        elif cur is not None and ":" in line:
            head, value = line.split(":", 1)
            name, *ps = head.split(";")
            params = dict(p.split("=", 1) for p in ps if "=" in p)
            cur.setdefault(name.upper(), (value, params))
    cands = []
    for i, v in enumerate(out):
        try:
            if "DTSTART" not in v:
                continue
            start, all_day = _parse_dt(v["DTSTART"][0], v["DTSTART"][1], default_tz)
            if "DTEND" in v:
                end, _ = _parse_dt(v["DTEND"][0], v["DTEND"][1], default_tz)
            elif "DURATION" in v:
                end = start + _duration(v["DURATION"][0])
            else:
                end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
            rrule = v.get("RRULE", ("", {}))[0].upper()
            recurrence = "none"
            if "FREQ=DAILY" in rrule:
                recurrence = "daily"
            elif "FREQ=WEEKLY" in rrule:
                recurrence = "weekdays" if "BYDAY=MO,TU,WE,TH,FR" in rrule else "weekly"
            until = None
            m = re.search(r"UNTIL=(\d{8})", rrule)
            if m:
                until = datetime.strptime(m[1], "%Y%m%d").date().isoformat()
            local_s = from_utc_naive(start, default_tz) if not all_day else start
            local_e = from_utc_naive(end, default_tz) if not all_day else end
            issues = []
            if "BYDAY" in rrule and recurrence == "weekly":
                issues.append("Weekly rule with specific days simplified to 'weekly on the start day'.")
            cands.append({
                "id": f"ics{i}", "kind": "event", "title": _unesc(v.get("SUMMARY", ("(no title)", {}))[0])[:200],
                "date": local_s.date().isoformat(), "weekday": None,
                "start": None if all_day else local_s.strftime("%H:%M"),
                "end": None if all_day else local_e.strftime("%H:%M"),
                "all_day": all_day, "recurrence": recurrence, "until": until, "category": "general",
                "confidence": "high", "issues": issues, "source": "ICS",
                "uid": v.get("UID", ("", {}))[0][:300],
            })
        except (ValueError, KeyError):
            continue
    return cands
