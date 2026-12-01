"""Provider interface. Adding Outlook (Microsoft Graph) or CalDAV later = one new class with these
methods; the sync engine and the rest of the app don't change."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass
class ExternalEvent:
    id: str
    etag: str
    title: str
    start_utc: datetime
    end_utc: datetime
    all_day: bool = False
    description: str = ""
    location: str = ""
    status: str = "confirmed"  # confirmed | cancelled
    recurring_event_id: str | None = None
    updated: str = ""


@dataclass
class ExternalCalendar:
    id: str
    name: str
    primary: bool = False
    writable: bool = True


class ProviderError(RuntimeError):
    pass


class CalendarProvider(ABC):
    name: str

    @abstractmethod
    def connected(self) -> bool: ...

    @abstractmethod
    def list_calendars(self) -> list[ExternalCalendar]: ...

    @abstractmethod
    def list_events(self, calendar_id: str, time_min: datetime, time_max: datetime) -> list[ExternalEvent]: ...

    @abstractmethod
    def upsert_event(self, calendar_id: str, event_id: str | None, body: dict, new_id: str) -> ExternalEvent: ...

    @abstractmethod
    def delete_event(self, calendar_id: str, event_id: str) -> None: ...
