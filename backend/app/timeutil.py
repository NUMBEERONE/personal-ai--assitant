"""Time-zone helpers.

Rule used everywhere in this project: the database stores naive UTC datetimes;
anything shown to the user is converted to the user's own time zone first.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


def utcnow() -> datetime:
    """Naive UTC 'now' (the storage format)."""
    return datetime.now(UTC).replace(tzinfo=None)


def to_utc_naive(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("to_utc_naive needs an aware datetime")
    return dt.astimezone(UTC).replace(tzinfo=None)


def from_utc_naive(dt: datetime, tz: str) -> datetime:
    """Stored naive UTC -> aware datetime in the user's zone."""
    return dt.replace(tzinfo=UTC).astimezone(ZoneInfo(tz))


def local_to_utc(d: date, t: time, tz: str) -> datetime:
    """Combine a local wall-clock date and time in `tz` and return naive UTC.

    zoneinfo resolves DST gaps/overlaps using fold=0 (the first occurrence),
    which is the behaviour people expect for alarms ("7:00 means 7:00 on the clock").
    """
    return to_utc_naive(datetime.combine(d, t, tzinfo=ZoneInfo(tz)))


def local_today(tz: str, now_utc: datetime | None = None) -> date:
    now_utc = now_utc or utcnow()
    return from_utc_naive(now_utc, tz).date()


def day_bounds_utc(d: date, tz: str) -> tuple[datetime, datetime]:
    """[start, end) of a local calendar day, as naive UTC."""
    start = local_to_utc(d, time(0, 0), tz)
    end = local_to_utc(d + timedelta(days=1), time(0, 0), tz)
    return start, end


def fmt_time(dt_utc: datetime, tz: str) -> str:
    local = from_utc_naive(dt_utc, tz)
    return local.strftime("%I:%M %p").lstrip("0")


def fmt_day(d: date) -> str:
    return d.strftime("%A %d %b %Y")
