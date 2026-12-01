"""Google Calendar provider (official API client + OAuth 2.0).

Security:
- OAuth "authorization code" flow with PKCE and a random `state`; the user signs in on Google's
  own page - the app never sees the Google password.
- Minimal scopes: read/write *events* and read the *calendar list*. No Gmail, no Drive.
- The token file is owner-only (chmod 600 where supported) and never logged.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from app.calendars.base import CalendarProvider, ExternalCalendar, ExternalEvent, ProviderError

log = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.calendarlist.readonly"]


def _to_utc_naive(value: dict) -> tuple[datetime, bool]:
    if "dateTime" in value:
        dt = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).replace(tzinfo=None), False
    d = datetime.fromisoformat(value["date"])  # all-day: midnight UTC marker
    return d, True


def parse_item(item: dict) -> ExternalEvent | None:
    if "start" not in item or "end" not in item:
        if item.get("status") == "cancelled":  # deleted instances come back as stubs
            return ExternalEvent(id=item["id"], etag=item.get("etag", ""), title="", start_utc=datetime.min,
                                 end_utc=datetime.min, status="cancelled")
        return None
    start, all_day = _to_utc_naive(item["start"])
    end, _ = _to_utc_naive(item["end"])
    return ExternalEvent(id=item["id"], etag=item.get("etag", ""), title=item.get("summary") or "(no title)",
                         start_utc=start, end_utc=end, all_day=all_day,
                         description=item.get("description", ""), location=item.get("location", ""),
                         status=item.get("status", "confirmed"), recurring_event_id=item.get("recurringEventId"),
                         updated=item.get("updated", ""))


class GoogleProvider(CalendarProvider):
    name = "google"

    def __init__(self, token_path: Path, client_file: str, service=None):
        self.token_path = Path(token_path)
        self.client_file = client_file
        self._service = service  # injected in tests

    # ---- OAuth
    def client_configured(self) -> bool:
        return Path(self.client_file).is_file()

    def connected(self) -> bool:
        return self._service is not None or self.token_path.is_file()

    def _flow(self, redirect_uri: str, state: str | None = None, verifier: str | None = None):
        from google_auth_oauthlib.flow import Flow
        if not self.client_configured():
            raise ProviderError("Google OAuth client file not found. See README > Google Calendar setup.")
        flow = Flow.from_client_secrets_file(self.client_file, scopes=SCOPES, redirect_uri=redirect_uri, state=state,
                                             code_verifier=verifier, autogenerate_code_verifier=verifier is None)
        return flow

    def auth_url(self, redirect_uri: str) -> tuple[str, str, str]:
        flow = self._flow(redirect_uri)
        url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true")
        return url, state, flow.code_verifier

    def finish_auth(self, code: str, redirect_uri: str, state: str, verifier: str) -> None:
        flow = self._flow(redirect_uri, state=state, verifier=verifier)
        if redirect_uri.startswith("http://localhost") or redirect_uri.startswith("http://127.0.0.1"):
            os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")  # loopback only; Google allows http there
        flow.fetch_token(code=code)
        self._save(flow.credentials.to_json())
        self._service = None

    def _save(self, data: str) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(data, encoding="utf-8")
        try:
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass

    def disconnect(self) -> None:
        if self.token_path.is_file():
            try:
                creds = json.loads(self.token_path.read_text(encoding="utf-8"))
                import httpx
                httpx.post("https://oauth2.googleapis.com/revoke", params={"token": creds.get("refresh_token") or creds.get("token")},
                           timeout=5)
            except Exception:
                log.warning("Could not revoke the Google token remotely; deleting it locally anyway.")
            self.token_path.unlink()
        self._service = None

    def service(self):
        if self._service is not None:
            return self._service
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        if not self.token_path.is_file():
            raise ProviderError("Google Calendar is not connected.")
        creds = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            self._save(creds.to_json())
        return build("calendar", "v3", credentials=creds, cache_discovery=False)

    # ---- data
    def list_calendars(self) -> list[ExternalCalendar]:
        items = self.service().calendarList().list().execute().get("items", [])
        return [ExternalCalendar(i["id"], i.get("summaryOverride") or i.get("summary", i["id"]), bool(i.get("primary")),
                                 i.get("accessRole") in ("owner", "writer")) for i in items]

    def list_events(self, calendar_id: str, time_min: datetime, time_max: datetime) -> list[ExternalEvent]:
        out, token = [], None
        while True:
            res = self.service().events().list(
                calendarId=calendar_id, timeMin=time_min.isoformat() + "Z", timeMax=time_max.isoformat() + "Z",
                singleEvents=True, showDeleted=True, maxResults=250, pageToken=token).execute()
            for item in res.get("items", []):
                ev = parse_item(item)
                if ev:
                    out.append(ev)
            token = res.get("nextPageToken")
            if not token:
                return out

    def upsert_event(self, calendar_id: str, event_id: str | None, body: dict, new_id: str) -> ExternalEvent:
        from googleapiclient.errors import HttpError
        ev_api = self.service().events()
        if event_id:
            res = ev_api.update(calendarId=calendar_id, eventId=event_id, body=body).execute()
        else:
            try:
                res = ev_api.insert(calendarId=calendar_id, body={**body, "id": new_id}).execute()
            except HttpError as exc:
                if getattr(exc, "status_code", None) == 409 or "duplicate" in str(exc).lower():
                    # a previous attempt already created it -> update instead of duplicating
                    res = ev_api.update(calendarId=calendar_id, eventId=new_id, body=body).execute()
                else:
                    raise
        parsed = parse_item(res)
        if not parsed:
            raise ProviderError("Google returned an event without times.")
        return parsed

    def delete_event(self, calendar_id: str, event_id: str) -> None:
        from googleapiclient.errors import HttpError
        try:
            self.service().events().delete(calendarId=calendar_id, eventId=event_id).execute()
        except HttpError as exc:
            if getattr(exc, "status_code", None) not in (404, 410):
                raise
