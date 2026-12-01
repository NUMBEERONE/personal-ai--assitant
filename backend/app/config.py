"""Settings from environment variables / backend/.env. Secrets never live in code."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    host: str
    port: int
    timezone: str
    ollama_url: str
    ollama_model: str
    ollama_timeout: float
    google_client_file: str
    public_base_url: str
    max_upload_mb: int
    dispatch_interval: int
    horizon_days: int
    session_hours: int
    web_dir: Path


def load_settings(env_file: str | os.PathLike | None = None) -> Settings:
    load_dotenv(env_file or BACKEND_ROOT / ".env", override=False)
    data_dir = Path(os.getenv("DATA_DIR", str(BACKEND_ROOT / "data"))).resolve()
    tz = os.getenv("TIMEZONE", "Asia/Kathmandu")
    try:
        ZoneInfo(tz)
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError(f"TIMEZONE '{tz}' is not a valid IANA zone") from exc
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    return Settings(
        data_dir=data_dir,
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{(data_dir / 'assistant.db').as_posix()}"),
        host=host,
        port=port,
        timezone=tz,
        ollama_url=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
        ollama_timeout=float(os.getenv("OLLAMA_TIMEOUT", "120")),
        google_client_file=os.getenv("GOOGLE_CLIENT_FILE", str(BACKEND_ROOT / "secrets" / "google_client.json")),
        public_base_url=os.getenv("PUBLIC_BASE_URL", f"http://localhost:{port}").rstrip("/"),
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "10")),
        dispatch_interval=int(os.getenv("DISPATCH_INTERVAL_SECONDS", "30")),
        horizon_days=int(os.getenv("SCHEDULE_HORIZON_DAYS", "8")),
        session_hours=int(os.getenv("SESSION_HOURS", "168")),
        web_dir=Path(os.getenv("WEB_DIR", str(PROJECT_ROOT / "web"))).resolve(),
    )
