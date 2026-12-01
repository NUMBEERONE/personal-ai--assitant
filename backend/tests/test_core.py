"""Events, reminders, dispatcher, alarms, wake planning, time zones, restart."""
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from app import dispatcher
from app.db import Database, prefs
from app.models import Event, Notification, Reminder
from app.services import alarms, events, reminders, tasks
from app.services.errors import ValidationError
from app.services.events import EventInput
from app.services.schedule import occurrences
from app.timeutil import from_utc_naive, local_to_utc
from tests.conftest import NOW, TOMORROW, TZ, ev_input


def pending(s, kind=None):
    q = select(Reminder).where(Reminder.status == "pending")
    return list(s.scalars(q.where(Reminder.kind == kind) if kind else q))


def test_create_validates_and_is_idempotent(db):
    with db.session() as s:
        a = events.create(s, ev_input("College", TOMORROW, 9, 240, category="college"), now=NOW)
        b = events.create(s, ev_input("college", TOMORROW, 9, 240, category="college"), now=NOW)
        assert a.created and not b.created and a.event.id == b.event.id
        with pytest.raises(ValidationError):
            events.create(s, ev_input("", TOMORROW, 9), now=NOW)
        with pytest.raises(ValidationError):
            events.create(s, ev_input("x", TOMORROW, 9, category="hacking"), now=NOW)
        bad = ev_input("x", TOMORROW, 9)
        bad.end_utc = bad.start_utc
        with pytest.raises(ValidationError):
            events.create(s, bad, now=NOW)


def test_update_replaces_reminders_and_detects_conflicts(db):
    with db.session() as s:
        college = events.create(s, ev_input("College", TOMORROW, 9, 240, category="college"), now=NOW).event
        study = events.create(s, ev_input("Study", TOMORROW, 18), now=NOW).event
        old_keys = {r.dedupe_key for r in pending(s, "event") if r.ref_id == study.id}
        res = events.update(s, study.id, {"start_utc": local_to_utc(TOMORROW, time(10), TZ)}, now=NOW)
        assert [c.event.title for c in res.conflicts] == ["College"]
        assert res.event.end_utc - res.event.start_utc == timedelta(hours=1)
        live = [r for r in pending(s, "event") if r.ref_id == study.id]
        assert len(live) == 1 and live[0].dedupe_key not in old_keys and live[0].ref_version == 2
        assert {r.status for r in s.scalars(select(Reminder).where(Reminder.dedupe_key.in_(old_keys)))} == {"cancelled"}


def test_dispatcher_no_stale_and_no_duplicates(db):
    with db.session() as s:
        ev = events.create(s, ev_input("Gym", TOMORROW, 18), now=NOW).event
        old_fire = ev.start_utc - timedelta(minutes=15)
        events.update(s, ev.id, {"start_utc": local_to_utc(TOMORROW, time(19), TZ)}, now=NOW)
    rep = dispatcher.tick(db, now=old_fire + timedelta(seconds=5))
    assert rep.sent == 0                                     # the 17:45 reminder for the old slot never fires
    new_fire = local_to_utc(TOMORROW, time(18, 45), TZ)
    assert dispatcher.tick(db, now=new_fire + timedelta(seconds=5)).sent == 1
    assert dispatcher.tick(db, now=new_fire + timedelta(seconds=40)).sent == 0
    with db.session() as s:
        assert [n.title for n in s.scalars(select(Notification)) if n.kind == "event"] == ["Gym in 15 min"]


def test_missed_after_downtime_and_late_within_grace(db):
    with db.session() as s:
        ev = events.create(s, ev_input("Class", TOMORROW, 9), now=NOW).event
        fire = ev.start_utc - timedelta(minutes=15)
    assert dispatcher.tick(db, now=fire + timedelta(hours=5), grace_minutes=180).missed >= 1


def test_briefing_uses_only_real_data(db):
    with db.session() as s:
        events.create(s, ev_input("College", TOMORROW, 9, 240, category="college"), now=NOW)
        tasks.create(s, "Submit GRC assignment", priority="high", now=NOW)
    dispatcher.tick(db, now=NOW)  # creates briefing rows ahead
    dispatcher.tick(db, now=local_to_utc(TOMORROW, time(6, 30), TZ) + timedelta(seconds=1))
    with db.session() as s:
        b = [n for n in s.scalars(select(Notification)) if n.kind == "briefing"][-1]
        assert b.title == "Good morning!" and "College" in b.body and "1 open task" in b.body and "1 important" in b.body


def test_recurring_weekly_and_dst(db):
    with db.session() as s:
        prefs(s).timezone = "America/New_York"
        start = local_to_utc(date(2026, 3, 2), time(7), "America/New_York")  # Monday before DST (8 Mar)
        ev = events.create(s, EventInput("Run", start, start + timedelta(minutes=30), recurrence="weekly"),
                           now=datetime(2026, 3, 1)).event
        occ = occurrences(ev, datetime(2026, 3, 1), datetime(2026, 3, 20))
        assert [from_utc_naive(o.start_utc, "America/New_York").strftime("%m-%d %H:%M") for o in occ] == \
            ["03-02 07:00", "03-09 07:00", "03-16 07:00"]
        assert [o.start_utc.hour for o in occ] == [12, 11, 11]


def test_wake_plan_prefers_routine_unless_too_late(db):
    with db.session() as s:
        events.create(s, ev_input("College", TOMORROW, 10, 240, category="college"), now=NOW)  # Saturday
        p = alarms.plan_wake(s, TOMORROW, NOW)
        assert p.wake_time == "08:00" and p.anchor["title"] == "College"  # 10:00 - 75 min = 08:45 > usual 08:00
        events.create(s, ev_input("Work", TOMORROW, 8, category="work"), now=NOW)
        p2 = alarms.plan_wake(s, TOMORROW, NOW)
        assert p2.wake_time == "06:45" and p2.anchor["title"] == "Work"
        assert p2.bedtime == "23:15"


def test_wake_plan_never_changes_existing_alarm_silently(db):
    with db.session() as s:
        al, _ = alarms.create(s, "09:00", one_time_date=TOMORROW, now=NOW)
        events.create(s, ev_input("Exam", TOMORROW, 8, category="exam"), now=NOW)
        plan = alarms.plan_wake(s, TOMORROW, NOW)
        assert plan.existing_alarm["time_local"] == "09:00" and any("Nothing is changed" in w for w in plan.warnings)
        assert alarms.get(s, al.id).time_local == "09:00"
        alarms.apply_wake_plan(s, plan, NOW)  # explicit user action
        assert alarms.get(s, al.id).time_local == plan.wake_time


def test_alarm_companions_and_disable(db):
    with db.session() as s:
        al, _ = alarms.create(s, "06:00", days="weekdays", now=NOW)
        assert len(pending(s, "alarm")) >= 4 and len(pending(s, "bedtime")) >= 4
        alarms.update(s, al.id, {"enabled": False}, NOW)
        assert pending(s, "alarm") == [] and pending(s, "bedtime") == []
        with pytest.raises(ValidationError):
            alarms.create(s, "25:00", one_time_date=TOMORROW, now=NOW)


def test_restart_keeps_everything(tmp_path):
    url = f"sqlite:///{(tmp_path / 'r.db').as_posix()}"
    db1 = Database(url, TZ)
    with db1.session() as s:
        events.create(s, ev_input("Persisted", TOMORROW, 9), now=NOW)
        alarms.create(s, "06:00", days="daily", now=NOW)
        reminders.reconcile_all(s, NOW)
        n = len(pending(s))
    db1.engine.dispose()
    db2 = Database(url, TZ)
    with db2.session() as s:
        assert s.scalar(select(Event.title)) == "Persisted"
        assert reminders.reconcile_all(s, NOW) == (0, 0) and len(pending(s)) == n
