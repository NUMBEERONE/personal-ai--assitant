"""Database models (SQLite via SQLAlchemy). All datetimes are naive UTC; see timeutil.py.

Single-user, local-first: there is one owner. Devices (phones) and dashboard sessions are
separate credentials that can be revoked individually.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.timeutil import utcnow

CATEGORIES = ("college", "work", "study", "cybersecurity", "collegebot", "grc", "exam", "assignment",
              "personal", "fitness", "meeting", "sleep", "general")
PRIORITIES = ("low", "normal", "high")
RECURRENCES = ("none", "daily", "weekdays", "weekly")


class Base(DeclarativeBase):
    pass


class SchemaVersion(Base):
    __tablename__ = "schema_version"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Preference(Base):
    """Singleton row (id=1) with the owner's settings and routines."""
    __tablename__ = "preferences"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    timezone: Mapped[str] = mapped_column(String(64))
    ollama_model: Mapped[str] = mapped_column(String(100), default="")
    default_reminders: Mapped[str] = mapped_column(String(64), default="15")
    briefing_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    briefing_time: Mapped[str] = mapped_column(String(5), default="06:30")
    evening_review_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    evening_review_time: Mapped[str] = mapped_column(String(5), default="21:00")
    # wake-up planning
    prep_minutes: Mapped[int] = mapped_column(Integer, default=45)
    travel_minutes: Mapped[int] = mapped_column(Integer, default=30)
    min_sleep_hours: Mapped[float] = mapped_column(Float, default=7.5)
    weekday_wake: Mapped[str] = mapped_column(String(5), default="06:30")
    weekend_wake: Mapped[str] = mapped_column(String(5), default="08:00")
    weekday_bedtime: Mapped[str] = mapped_column(String(5), default="23:00")
    weekend_bedtime: Mapped[str] = mapped_column(String(5), default="23:30")
    snooze_minutes: Mapped[int] = mapped_column(Integer, default=9)
    alarm_sound: Mapped[str] = mapped_column(String(40), default="default")
    google_sync_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    google_default_calendar: Mapped[str] = mapped_column(String(200), default="primary")


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    location: Mapped[str] = mapped_column(String(200), default="")
    start_utc: Mapped[datetime] = mapped_column(DateTime, index=True)
    end_utc: Mapped[datetime] = mapped_column(DateTime)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    timezone: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(20), default="general")
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    recurrence: Mapped[str] = mapped_column(String(10), default="none")
    recurrence_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    reminder_offsets: Mapped[str] = mapped_column(String(64), default="15")
    status: Mapped[str] = mapped_column(String(12), default="scheduled", index=True)  # scheduled|done|cancelled
    version: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(String(20), default="local")  # local|chat|document|google|ics
    # calendar provider link
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)  # "google"
    external_calendar_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    external_event_id: Mapped[str | None] = mapped_column(String(1024), nullable=True, index=True)
    external_etag: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sync_state: Mapped[str] = mapped_column(String(16), default="local_only")
    # local_only | pending_push | synced | pending_delete | conflict | error
    sync_error: Mapped[str] = mapped_column(String(300), default="")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class EventHistory(Base):
    __tablename__ = "event_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    action: Mapped[str] = mapped_column(String(20))
    actor: Mapped[str] = mapped_column(String(20), default="user")  # user|assistant|sync|document
    snapshot: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str] = mapped_column(Text, default="")
    due_utc: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    priority: Mapped[str] = mapped_column(String(10), default="normal")
    category: Mapped[str] = mapped_column(String(20), default="general")
    status: Mapped[str] = mapped_column(String(10), default="open")  # open|done
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Alarm(Base):
    __tablename__ = "alarms"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(120), default="Wake up")
    time_local: Mapped[str] = mapped_column(String(5))
    one_time_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    days: Mapped[str] = mapped_column(String(20), default="")  # "0,1,2,3,4" (Mon=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("events.id"), nullable=True)
    sound: Mapped[str] = mapped_column(String(40), default="default")
    snooze_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Reminder(Base):
    """One concrete notification moment. `dedupe_key` (unique) includes the source version, so an
    edit makes old rows unwanted -> cancelled, and retries can never duplicate."""
    __tablename__ = "reminders"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_reminder_key"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(12))  # event|task|briefing|review|bedtime
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ref_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    occurrence_utc: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fire_at_utc: Mapped[datetime] = mapped_column(DateTime, index=True)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    dedupe_key: Mapped[str] = mapped_column(String(300))
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Notification(Base):
    """What the dashboard and phone show. Created by the reminder dispatcher."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(12))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    read: Mapped[bool] = mapped_column(Boolean, default=False)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    original_name: Mapped[str] = mapped_column(String(200))   # display only, never used as a path
    stored_name: Mapped[str] = mapped_column(String(80))      # random hex + safe extension
    kind: Mapped[str] = mapped_column(String(8))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="uploaded")  # uploaded|reviewed|imported|failed
    candidates_json: Mapped[str] = mapped_column(Text, default="[]")
    error: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CalendarLink(Base):
    __tablename__ = "calendar_links"
    __table_args__ = (UniqueConstraint("provider", "calendar_id", name="uq_calendar_link"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(20))
    calendar_id: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200), default="")
    import_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), default="")


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(10))  # web|device
    name: Mapped[str] = mapped_column(String(80), default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class Secret(Base):
    """Small key/value store for hashes and the pairing code (never plaintext secrets)."""
    __tablename__ = "secrets"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
