"""To-do tasks (things to finish), separate from time-blocked events."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CATEGORIES, PRIORITIES, Task
from app.services import reminders
from app.services.errors import NotFound, ValidationError
from app.timeutil import utcnow


def to_dict(t: Task) -> dict:
    return {"id": t.id, "title": t.title, "notes": t.notes, "due_utc": t.due_utc.isoformat() if t.due_utc else None,
            "priority": t.priority, "category": t.category, "status": t.status,
            "completed_at": t.completed_at.isoformat() if t.completed_at else None}


def _validate(title: str, priority: str, category: str) -> None:
    if not (title or "").strip() or len(title) > 200:
        raise ValidationError("A task needs a title (max 200 characters).")
    if priority not in PRIORITIES or category not in CATEGORIES:
        raise ValidationError("Invalid priority or category.")


def create(s: Session, title: str, *, due_utc: datetime | None = None, priority: str = "normal",
           category: str = "general", notes: str = "", now: datetime | None = None) -> tuple[Task, bool]:
    _validate(title, priority, category)
    dup = s.scalar(select(Task).where(Task.status == "open", Task.title == title.strip(), Task.due_utc == due_utc))
    if dup:
        return dup, False
    t = Task(title=title.strip(), notes=notes.strip(), due_utc=due_utc, priority=priority, category=category)
    s.add(t)
    s.flush()
    reminders.sync_task(s, t, now or utcnow())
    return t, True


def get(s: Session, task_id: int) -> Task:
    t = s.get(Task, task_id)
    if not t:
        raise NotFound(f"No task #{task_id}.")
    return t


def update(s: Session, task_id: int, changes: dict, now: datetime | None = None) -> Task:
    t = get(s, task_id)
    allowed = {"title", "notes", "due_utc", "priority", "category"}
    if set(changes) - allowed:
        raise ValidationError("Unknown task field.")
    _validate(changes.get("title", t.title), changes.get("priority", t.priority), changes.get("category", t.category))
    for k, v in changes.items():
        setattr(t, k, v.strip() if isinstance(v, str) else v)
    t.updated_at = utcnow()
    s.flush()
    reminders.sync_task(s, t, now or utcnow())
    return t


def set_done(s: Session, task_id: int, done: bool = True) -> Task:
    t = get(s, task_id)
    t.status = "done" if done else "open"
    t.completed_at = utcnow() if done else None
    t.updated_at = utcnow()
    if done:
        reminders.cancel_for(s, "task", t.id)
    return t


def delete(s: Session, task_id: int) -> None:
    t = get(s, task_id)
    reminders.cancel_for(s, "task", t.id)
    s.delete(t)


def open_tasks(s: Session) -> list[Task]:
    return list(s.scalars(select(Task).where(Task.status == "open")
                          .order_by(Task.due_utc.is_(None), Task.due_utc, Task.priority.desc())))
