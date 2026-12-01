"""REST API. Every route except /api/health, login, device pairing and the ICS feed needs auth."""
from __future__ import annotations

import asyncio
import secrets
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import security
from app.api.deps import COOKIE, Auth, AppState, session, state
from app.calendars import ics, sync
from app.calendars.base import ProviderError
from app.db import prefs
from app.documents import service as docs
from app.llm import assistant
from app.models import Alarm, CalendarLink, Document, Event, EventHistory, Notification, Session as DevSession
from app.services import alarms, events, tasks
from app.services.errors import NotFound, ValidationError
from app.services.events import EventInput
from app.services.schedule import between, day
from app.timeutil import day_bounds_utc, from_utc_naive, local_to_utc, utcnow

router = APIRouter(prefix="/api")


def _local(s, dt: datetime) -> str:
    return from_utc_naive(dt, prefs(s).timezone).isoformat()


def _occ_dict(s, o) -> dict:
    d = events.to_dict(o.event)
    d["occ_start_local"] = _local(s, o.start_utc)
    d["occ_end_local"] = _local(s, o.end_utc)
    return d


def _guard(fn):
    """Map service errors to HTTP codes."""
    try:
        return fn()
    except ValidationError as exc:
        raise HTTPException(422, str(exc))
    except NotFound as exc:
        raise HTTPException(404, str(exc))


# ---------------------------------------------------------------- auth & system
class LoginIn(BaseModel):
    key: str = Field(max_length=200)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, s=Depends(session)):
    st: AppState = state(request)
    ip = request.client.host if request.client else "?"
    if not st.login_limiter.allow(ip):
        raise HTTPException(429, "Too many attempts; wait a few minutes.")
    if not security.check_admin_key(s, body.key.strip()):
        raise HTTPException(401, "Wrong key.")
    token = security.new_session(s, "web", "dashboard", st.settings.session_hours)
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=st.settings.session_hours * 3600,
                        secure=st.settings.public_base_url.startswith("https"), path="/")
    return {"ok": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response, s=Depends(session)):
    sess = security.lookup_session(s, request.cookies.get(COOKIE, ""), "web")
    if sess:
        sess.revoked = True
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(who=Auth):
    return who


@router.get("/health")
def health(request: Request):
    return {"ok": state(request).db.healthy()}


@router.get("/system/status")
def system_status(request: Request, who=Auth, s=Depends(session)):
    st = state(request)
    p = prefs(s)
    return {"ollama": st.ollama.status(), "google": {"client_configured": st.google.client_configured(),
                                                     "connected": st.google.connected(),
                                                     "sync_enabled": p.google_sync_enabled},
            "timezone": p.timezone, "now_local": _local(s, utcnow())}


# ---------------------------------------------------------------- settings
class SettingsIn(BaseModel):
    timezone: str | None = None
    ollama_model: str | None = None
    default_reminders: str | None = None
    briefing_enabled: bool | None = None
    briefing_time: str | None = None
    evening_review_enabled: bool | None = None
    evening_review_time: str | None = None
    prep_minutes: int | None = Field(None, ge=0, le=240)
    travel_minutes: int | None = Field(None, ge=0, le=300)
    min_sleep_hours: float | None = Field(None, ge=3, le=12)
    weekday_wake: str | None = None
    weekend_wake: str | None = None
    weekday_bedtime: str | None = None
    weekend_bedtime: str | None = None
    snooze_minutes: int | None = Field(None, ge=1, le=60)
    alarm_sound: str | None = Field(None, max_length=40)
    google_sync_enabled: bool | None = None
    google_default_calendar: str | None = Field(None, max_length=200)


PREF_FIELDS = list(SettingsIn.model_fields)


@router.get("/settings")
def get_settings(request: Request, who=Auth, s=Depends(session)):
    p = prefs(s)
    out = {k: getattr(p, k) for k in PREF_FIELDS}
    out["ollama_model"] = p.ollama_model or state(request).ollama.model
    return out


@router.put("/settings")
def put_settings(body: SettingsIn, request: Request, who=Auth, s=Depends(session)):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    p = prefs(s)
    data = body.model_dump(exclude_none=True)
    for k in ("briefing_time", "evening_review_time", "weekday_wake", "weekend_wake", "weekday_bedtime", "weekend_bedtime"):
        if k in data and not alarms.HHMM.match(data[k]):
            raise HTTPException(422, f"{k} must be HH:MM")
    if "timezone" in data:
        try:
            ZoneInfo(data["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(422, "Unknown time zone")
    if "default_reminders" in data:
        data["default_reminders"] = _guard(lambda: events.parse_offsets(data["default_reminders"]))
    if "ollama_model" in data:
        models = state(request).ollama.status().get("models", [])
        if models and data["ollama_model"] not in models:
            raise HTTPException(422, f"Model not installed. Installed: {', '.join(models)}")
    for k, v in data.items():
        setattr(p, k, v)
    from app.services import reminders
    reminders.reconcile_all(s, utcnow(), state(request).settings.horizon_days)
    return {"ok": True}


# ---------------------------------------------------------------- events
class EventIn(BaseModel):
    title: str = Field(max_length=200)
    date: date
    start: str
    end: str | None = None
    duration_minutes: int | None = Field(None, ge=1, le=24 * 60)
    all_day: bool = False
    description: str = Field("", max_length=4000)
    location: str = Field("", max_length=200)
    category: str = "general"
    priority: str = "normal"
    recurrence: str = "none"
    recurrence_until: date | None = None
    reminder_offsets: str | None = None


def _times(s, d: date, start: str, end: str | None, dur: int | None, all_day: bool):
    tz = prefs(s).timezone
    if all_day:
        return datetime.combine(d, time(0)), datetime.combine(d + timedelta(days=1), time(0))
    if not alarms.HHMM.match(start or ""):
        raise HTTPException(422, "start must be HH:MM")
    st = local_to_utc(d, time(*map(int, start.split(":"))), tz)
    if end:
        if not alarms.HHMM.match(end):
            raise HTTPException(422, "end must be HH:MM")
        en = local_to_utc(d, time(*map(int, end.split(":"))), tz)
        if en <= st:
            en += timedelta(days=1)
    else:
        en = st + timedelta(minutes=dur or 60)
    return st, en


@router.get("/events")
def list_events(start: date, end: date, request: Request, who=Auth, s=Depends(session)):
    if (end - start).days > 62:
        raise HTTPException(422, "Range too large (max 62 days).")
    tz = prefs(s).timezone
    a, _ = day_bounds_utc(start, tz)
    b, _ = day_bounds_utc(end + timedelta(days=1), tz)
    return [_occ_dict(s, o) for o in between(s, a, b, include_done=True)]


@router.get("/events/conflicts")
def list_conflicts(who=Auth, s=Depends(session)):
    return [events.to_dict(e) for e in s.scalars(select(Event).where(Event.sync_state == "conflict"))]


@router.post("/events")
def create_event(body: EventIn, request: Request, who=Auth, s=Depends(session)):
    st, en = _times(s, body.date, body.start, body.end, body.duration_minutes, body.all_day)
    res = _guard(lambda: events.create(s, EventInput(body.title, st, en, body.description, body.location, body.category,
                                                     body.priority, body.recurrence, body.recurrence_until,
                                                     body.reminder_offsets, body.all_day),
                                       now=utcnow(), horizon_days=state(request).settings.horizon_days))
    return {"event": events.to_dict(res.event), "created": res.created,
            "conflicts": [_occ_dict(s, c) for c in res.conflicts]}


@router.put("/events/{event_id}")
def update_event(event_id: int, body: EventIn, request: Request, who=Auth, s=Depends(session)):
    st, en = _times(s, body.date, body.start, body.end, body.duration_minutes, body.all_day)
    changes = {"title": body.title, "start_utc": st, "end_utc": en, "description": body.description,
               "location": body.location, "category": body.category, "priority": body.priority,
               "recurrence": body.recurrence, "recurrence_until": body.recurrence_until, "all_day": body.all_day}
    if body.reminder_offsets is not None:
        changes["reminder_offsets"] = body.reminder_offsets
    res = _guard(lambda: events.update(s, event_id, changes, now=utcnow(),
                                       horizon_days=state(request).settings.horizon_days))
    return {"event": events.to_dict(res.event), "conflicts": [_occ_dict(s, c) for c in res.conflicts],
            "wake_followup": assistant.wake_followup(s, res.event, utcnow())}


@router.delete("/events/{event_id}")
def delete_event(event_id: int, who=Auth, s=Depends(session)):
    ev = _guard(lambda: events.cancel(s, event_id))
    return {"event": events.to_dict(ev)}


@router.post("/events/{event_id}/done")
def done_event(event_id: int, who=Auth, s=Depends(session)):
    return {"event": events.to_dict(_guard(lambda: events.complete(s, event_id)))}


@router.get("/events/{event_id}/history")
def event_history(event_id: int, who=Auth, s=Depends(session)):
    rows = s.scalars(select(EventHistory).where(EventHistory.event_id == event_id).order_by(EventHistory.id.desc()))
    return [{"action": r.action, "actor": r.actor, "at": r.at.isoformat()} for r in rows]


@router.get("/agenda")
def get_agenda(request: Request, d: date | None = None, who=Auth, s=Depends(session)):
    tz = prefs(s).timezone
    day0 = d or from_utc_naive(utcnow(), tz).date()
    return {"date": day0.isoformat(), "events": [_occ_dict(s, o) for o in day(s, day0, tz)],
            "tasks": [tasks.to_dict(t) for t in tasks.open_tasks(s)],
            "wake_plan": alarms.plan_wake(s, day0 + timedelta(days=1)).as_dict()}


# ---------------------------------------------------------------- tasks
class TaskIn(BaseModel):
    title: str = Field(max_length=200)
    due_date: date | None = None
    due_time: str | None = None
    priority: str = "normal"
    category: str = "general"
    notes: str = Field("", max_length=4000)


def _due(s, body: TaskIn):
    if not body.due_date:
        return None
    t = body.due_time if body.due_time and alarms.HHMM.match(body.due_time) else "23:59"
    return local_to_utc(body.due_date, time(*map(int, t.split(":"))), prefs(s).timezone)


@router.get("/tasks")
def list_tasks(include_done: bool = False, who=Auth, s=Depends(session)):
    from app.models import Task
    q = select(Task) if include_done else select(Task).where(Task.status == "open")
    return [tasks.to_dict(t) for t in s.scalars(q.order_by(Task.status, Task.due_utc))]


@router.post("/tasks")
def create_task(body: TaskIn, who=Auth, s=Depends(session)):
    t, created = _guard(lambda: tasks.create(s, body.title, due_utc=_due(s, body), priority=body.priority,
                                             category=body.category, notes=body.notes))
    return {"task": tasks.to_dict(t), "created": created}


@router.put("/tasks/{task_id}")
def update_task(task_id: int, body: TaskIn, who=Auth, s=Depends(session)):
    t = _guard(lambda: tasks.update(s, task_id, {"title": body.title, "due_utc": _due(s, body), "priority": body.priority,
                                                 "category": body.category, "notes": body.notes}))
    return {"task": tasks.to_dict(t)}


@router.post("/tasks/{task_id}/done")
def done_task(task_id: int, done: bool = True, who=Auth, s=Depends(session)):
    return {"task": tasks.to_dict(_guard(lambda: tasks.set_done(s, task_id, done)))}


@router.delete("/tasks/{task_id}")
def delete_task(task_id: int, who=Auth, s=Depends(session)):
    _guard(lambda: tasks.delete(s, task_id))
    return {"ok": True}


# ---------------------------------------------------------------- alarms & wake planning
class AlarmIn(BaseModel):
    time_local: str
    one_time_date: date | None = None
    days: str = ""
    label: str = Field("Wake up", max_length=120)
    enabled: bool = True
    sound: str | None = None
    snooze_minutes: int | None = Field(None, ge=1, le=60)


@router.get("/alarms")
def list_alarms(who=Auth, s=Depends(session)):
    return [alarms.to_dict(a) for a in alarms.all_alarms(s)]


@router.post("/alarms")
def create_alarm(body: AlarmIn, request: Request, who=Auth, s=Depends(session)):
    a, created = _guard(lambda: alarms.create(s, body.time_local, one_time_date=body.one_time_date, days=body.days,
                                              label=body.label, horizon_days=state(request).settings.horizon_days))
    return {"alarm": alarms.to_dict(a), "created": created}


@router.put("/alarms/{alarm_id}")
def update_alarm(alarm_id: int, body: AlarmIn, request: Request, who=Auth, s=Depends(session)):
    ch = {"time_local": body.time_local, "label": body.label, "enabled": body.enabled,
          "snooze_minutes": body.snooze_minutes}
    if body.days:
        ch["days"] = body.days
    if body.one_time_date:
        ch["one_time_date"] = body.one_time_date
    if body.sound:
        ch["sound"] = body.sound
    return {"alarm": alarms.to_dict(_guard(lambda: alarms.update(s, alarm_id, ch,
                                                                 horizon_days=state(request).settings.horizon_days)))}


@router.delete("/alarms/{alarm_id}")
def delete_alarm(alarm_id: int, who=Auth, s=Depends(session)):
    _guard(lambda: alarms.delete(s, alarm_id))
    return {"ok": True}


@router.get("/wake-plan")
def wake_plan(d: date, who=Auth, s=Depends(session)):
    return alarms.plan_wake(s, d).as_dict()


class WakeApplyIn(BaseModel):
    date: date


@router.post("/wake-plan/apply")
def wake_apply(body: WakeApplyIn, request: Request, who=Auth, s=Depends(session)):
    plan = alarms.plan_wake(s, body.date)
    a = _guard(lambda: alarms.apply_wake_plan(s, plan, horizon_days=state(request).settings.horizon_days))
    return {"alarm": alarms.to_dict(a), "plan": plan.as_dict()}


# ---------------------------------------------------------------- assistant chat
class ChatIn(BaseModel):
    message: str = Field(max_length=2000)
    history: list[dict] = Field(default_factory=list, max_length=20)
    use_ai: bool = True


@router.post("/chat")
async def chat(body: ChatIn, request: Request, who=Auth):
    st = state(request)

    def run():
        with st.db.session() as s:
            model = prefs(s).ollama_model or None
            return assistant.chat(s, st.ollama if body.use_ai else None, body.message, body.history, utcnow(),
                                  st.proposals, model).as_dict()
    try:
        return await asyncio.to_thread(run)  # the model can take seconds; don't block the server
    except ValidationError as exc:
        raise HTTPException(422, str(exc))


class ApplyIn(BaseModel):
    proposal_id: str = Field(max_length=40)


@router.post("/chat/apply")
def chat_apply(body: ApplyIn, request: Request, who=Auth, s=Depends(session)):
    st = state(request)
    prop = st.proposals.pop(body.proposal_id)
    if not prop:
        raise HTTPException(410, "That suggestion expired or was already applied. Ask again.")
    return _guard(lambda: assistant.apply(s, prop, utcnow(), st.settings.horizon_days))


# ---------------------------------------------------------------- notifications
@router.get("/notifications")
def notifications(since_id: int = 0, who=Auth, s=Depends(session)):
    rows = s.scalars(select(Notification).where(Notification.id > since_id).order_by(Notification.id.desc()).limit(50))
    return [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "read": n.read,
             "created_at": n.created_at.isoformat()} for n in rows]


@router.post("/notifications/read")
def notifications_read(who=Auth, s=Depends(session)):
    for n in s.scalars(select(Notification).where(Notification.read.is_(False))):
        n.read = True
    return {"ok": True}


# ---------------------------------------------------------------- documents
@router.post("/documents")
async def upload(request: Request, file: UploadFile = File(...), who=Auth):
    st = state(request)
    max_bytes = st.settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)

    def run():
        with st.db.session() as s:
            tz = prefs(s).timezone
            d = docs.save_upload(s, st.settings.data_dir / "uploads", file.filename or "upload", data, max_bytes,
                                 from_utc_naive(utcnow(), tz).date(), tz)
            return docs.to_dict(d)
    try:
        return await asyncio.to_thread(run)
    except ValidationError as exc:
        raise HTTPException(422, str(exc))


@router.get("/documents")
def list_documents(who=Auth, s=Depends(session)):
    return [docs.to_dict(d, False) for d in s.scalars(select(Document).order_by(Document.id.desc()))]


@router.get("/documents/{doc_id}")
def get_document(doc_id: int, who=Auth, s=Depends(session)):
    return docs.to_dict(_guard(lambda: docs.get(s, doc_id)))


@router.post("/documents/{doc_id}/interpret")
async def interpret(doc_id: int, request: Request, who=Auth):
    st = state(request)

    def run():
        with st.db.session() as s:
            d = docs.get(s, doc_id)
            tz = prefs(s).timezone
            docs.interpret_with_ai(s, d, st.settings.data_dir / "uploads", st.ollama, from_utc_naive(utcnow(), tz).date())
            return docs.to_dict(d)
    try:
        return await asyncio.to_thread(run)
    except (ValidationError, NotFound) as exc:
        raise HTTPException(422, str(exc))


class ImportIn(BaseModel):
    items: list[dict] = Field(max_length=300)
    term_start: date
    term_end: date | None = None


@router.post("/documents/{doc_id}/import")
def import_doc(doc_id: int, body: ImportIn, request: Request, who=Auth, s=Depends(session)):
    d = _guard(lambda: docs.get(s, doc_id))
    if body.term_end and body.term_end < body.term_start:
        raise HTTPException(422, "Term end is before term start.")
    return docs.import_items(s, d, body.items, body.term_start, body.term_end, utcnow(),
                             state(request).settings.horizon_days)


# ---------------------------------------------------------------- calendars
@router.get("/calendars/status")
def calendars_status(request: Request, who=Auth, s=Depends(session)):
    st = state(request)
    links = [{"calendar_id": l.calendar_id, "name": l.name, "import_enabled": l.import_enabled,
              "last_synced_at": l.last_synced_at.isoformat() if l.last_synced_at else None, "last_error": l.last_error}
             for l in s.scalars(select(CalendarLink).where(CalendarLink.provider == "google"))]
    pending = s.scalar(select(Event.id).where(Event.sync_state.in_(("pending_push", "pending_delete"))).limit(1))
    conflicts = len(list(s.scalars(select(Event.id).where(Event.sync_state == "conflict"))))
    return {"google": {"client_configured": st.google.client_configured(), "connected": st.google.connected(),
                       "sync_enabled": prefs(s).google_sync_enabled, "default_calendar": prefs(s).google_default_calendar,
                       "links": links, "has_pending": pending is not None, "conflicts": conflicts},
            "providers_planned": ["outlook (Microsoft Graph)", "caldav (Apple iCloud)"]}


def _redirect_uri(st: AppState) -> str:
    return f"{st.settings.public_base_url}/api/calendars/google/callback"


@router.get("/calendars/google/connect")
def google_connect(request: Request, who=Auth):
    st = state(request)
    try:
        url, oauth_state, verifier = st.google.auth_url(_redirect_uri(st))
    except ProviderError as exc:
        raise HTTPException(422, str(exc))
    st.oauth_pending = {"state": oauth_state, "verifier": verifier, "at": utcnow()}
    return {"url": url}


@router.get("/calendars/google/callback")
def google_callback(request: Request, code: str = "", error: str = ""):
    """Google redirects the browser here. Protected by the one-time `state` value (+ PKCE)."""
    st = state(request)
    state_ = request.query_params.get("state", "")
    pend = st.oauth_pending
    st.oauth_pending = {}
    if error or not code or not pend or not secrets.compare_digest(pend.get("state", ""), state_) \
            or utcnow() - pend["at"] > timedelta(minutes=10):
        return RedirectResponse("/#/calendars?google=failed")
    try:
        st.google.finish_auth(code, _redirect_uri(st), pend["state"], pend["verifier"])
    except Exception:
        return RedirectResponse("/#/calendars?google=failed")
    with st.db.session() as s:
        try:
            for c in st.google.list_calendars():
                if c.primary and not s.scalar(select(CalendarLink).where(CalendarLink.provider == "google",
                                                                         CalendarLink.calendar_id == c.id)):
                    s.add(CalendarLink(provider="google", calendar_id=c.id, name=c.name))
        except Exception:
            pass
    return RedirectResponse("/#/calendars?google=connected")


@router.post("/calendars/google/disconnect")
def google_disconnect(request: Request, who=Auth, s=Depends(session)):
    state(request).google.disconnect()
    prefs(s).google_sync_enabled = False
    return {"ok": True}


@router.get("/calendars/google/calendars")
def google_calendars(request: Request, who=Auth):
    try:
        return [c.__dict__ for c in state(request).google.list_calendars()]
    except (ProviderError, Exception) as exc:
        raise HTTPException(502, f"Google: {type(exc).__name__}: {str(exc)[:200]}")


class LinkIn(BaseModel):
    calendar_id: str = Field(max_length=200)
    name: str = Field("", max_length=200)
    import_enabled: bool = True


@router.put("/calendars/google/links")
def set_link(body: LinkIn, who=Auth, s=Depends(session)):
    link = s.scalar(select(CalendarLink).where(CalendarLink.provider == "google",
                                               CalendarLink.calendar_id == body.calendar_id))
    if not link:
        link = CalendarLink(provider="google", calendar_id=body.calendar_id, name=body.name)
        s.add(link)
    link.import_enabled, link.name = body.import_enabled, body.name or link.name
    return {"ok": True}


@router.post("/calendars/sync")
def sync_now(request: Request, who=Auth, s=Depends(session)):
    st = state(request)
    if not st.google.connected():
        raise HTTPException(422, "Google Calendar is not connected.")
    rep = sync.sync_all(s, st.google, utcnow())
    return rep.__dict__


class ResolveIn(BaseModel):
    keep: str = Field(pattern="^(local|remote)$")


@router.post("/events/{event_id}/resolve")
def resolve(event_id: int, body: ResolveIn, request: Request, who=Auth, s=Depends(session)):
    ev = _guard(lambda: sync.resolve_conflict(s, state(request).google, event_id, body.keep, utcnow()))
    return {"event": events.to_dict(ev)}


@router.get("/calendars/export.ics")
def export_ics(who=Auth, s=Depends(session)):
    body = ics.export(list(s.scalars(select(Event).where(Event.status == "scheduled"))))
    return PlainTextResponse(body, media_type="text/calendar",
                             headers={"Content-Disposition": 'attachment; filename="schedule.ics"'})


@router.post("/calendars/feed-token")
def feed_token(request: Request, who=Auth, s=Depends(session)):
    token = security.rotate_feed_token(s)
    return {"url": f"{state(request).settings.public_base_url}/api/feed/{token}.ics",
            "note": "Anyone with this link can read your schedule. Rotating it disables the old link."}


@router.get("/feed/{token}.ics")
def feed(token: str, s=Depends(session)):
    if not security.check_feed_token(s, token):
        raise HTTPException(404, "Not found")
    return PlainTextResponse(ics.export(list(s.scalars(select(Event).where(Event.status == "scheduled")))),
                             media_type="text/calendar")


# ---------------------------------------------------------------- devices (Android)
@router.post("/devices/pairing-code")
def pairing_code(who=Auth, s=Depends(session)):
    if who["kind"] != "web":
        raise HTTPException(403, "Only the dashboard can pair devices.")
    return {"code": security.new_pairing_code(s), "expires_in_minutes": 10}


class PairIn(BaseModel):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    name: str = Field("Android phone", max_length=80)


@router.post("/devices/pair")
def pair(body: PairIn, request: Request, s=Depends(session)):
    st = state(request)
    if not st.pair_limiter.allow(request.client.host if request.client else "?"):
        raise HTTPException(429, "Too many attempts.")
    if not security.redeem_pairing_code(s, body.code):
        # Commit the failed-attempt counter BEFORE raising: an exception would roll the
        # transaction back and silently disable the 5-guesses brute-force limit.
        s.commit()
        raise HTTPException(401, "Wrong or expired pairing code.")
    return {"token": security.new_session(s, "device", body.name), "name": body.name}


@router.get("/devices")
def devices(who=Auth, s=Depends(session)):
    return [{"id": d.id, "name": d.name, "created_at": d.created_at.isoformat(),
             "last_used_at": d.last_used_at.isoformat() if d.last_used_at else None}
            for d in s.scalars(select(DevSession).where(DevSession.kind == "device", DevSession.revoked.is_(False)))]


@router.delete("/devices/{device_id}")
def revoke_device(device_id: int, who=Auth, s=Depends(session)):
    d = s.get(DevSession, device_id)
    if not d or d.kind != "device":
        raise HTTPException(404, "No such device")
    d.revoked = True
    return {"ok": True}


@router.get("/mobile/sync")
def mobile_sync(since_notification: int = 0, who=Auth, s=Depends(session)):
    """Everything the phone stores locally so alarms ring even when this server or Ollama is down."""
    p = prefs(s)
    now = utcnow()
    tz = p.timezone
    start, _ = day_bounds_utc(from_utc_naive(now, tz).date(), tz)
    occ = between(s, start, start + timedelta(days=7))
    return {"server_time_utc": now.isoformat() + "Z", "timezone": tz,
            "snooze_minutes": p.snooze_minutes, "alarm_sound": p.alarm_sound,
            "alarms": [alarms.to_dict(a) for a in alarms.all_alarms(s)],
            "events": [{"id": o.event.id, "title": o.event.title, "start": _local(s, o.start_utc),
                        "end": _local(s, o.end_utc), "category": o.event.category, "all_day": o.event.all_day,
                        "sync_state": o.event.sync_state} for o in occ],
            "notifications": [{"id": n.id, "title": n.title, "body": n.body}
                              for n in s.scalars(select(Notification).where(Notification.id > since_notification)
                                                 .order_by(Notification.id).limit(30))]}


class AlarmEventIn(BaseModel):
    alarm_id: int
    action: str = Field(pattern="^(rang|snoozed|dismissed)$")
    at: datetime | None = None


@router.post("/mobile/alarm-event")
def alarm_event(body: AlarmEventIn, who=Auth, s=Depends(session)):
    a = s.get(Alarm, body.alarm_id)
    if not a:
        raise HTTPException(404, "No such alarm")
    if body.action == "dismissed" and a.one_time_date and a.one_time_date <= from_utc_naive(utcnow(), prefs(s).timezone).date():
        a.enabled = False  # one-time alarm done
        a.version += 1
    return {"ok": True}
