"""Engine, transactional sessions, versioned migrations, singleton preferences."""
from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models import Base, Preference, SchemaVersion

log = logging.getLogger(__name__)


def _m1(engine: Engine) -> None:
    Base.metadata.create_all(engine)


MIGRATIONS: list[tuple[int, Callable[[Engine], None]]] = [(1, _m1)]


class Database:
    def __init__(self, url: str, timezone: str):
        if url.startswith("sqlite:///") and ":memory:" not in url:
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragmas(conn, _):  # pragma: no cover
                c = conn.cursor()
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA busy_timeout=5000")
                c.close()
        self._factory = sessionmaker(self.engine, expire_on_commit=False)
        self.migrate()
        with self.session() as s:
            if s.get(Preference, 1) is None:
                s.add(Preference(id=1, timezone=timezone))

    def migrate(self) -> int:
        SchemaVersion.__table__.create(self.engine, checkfirst=True)
        with Session(self.engine) as s:
            current = s.scalar(select(SchemaVersion.version).order_by(SchemaVersion.version.desc()).limit(1)) or 0
        for v, fn in MIGRATIONS:
            if v > current:
                log.info("Applying migration %s", v)
                fn(self.engine)
                with Session(self.engine) as s:
                    s.add(SchemaVersion(version=v))
                    s.commit()
                current = v
        return current

    @contextmanager
    def session(self):
        s = self._factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def healthy(self) -> bool:
        with self.engine.connect() as c:
            return c.execute(text("SELECT 1")).scalar() == 1


def prefs(s: Session) -> Preference:
    return s.get(Preference, 1)
