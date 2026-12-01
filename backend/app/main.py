"""App factory + entry point:  python -m app.main"""
from __future__ import annotations

import asyncio
import logging
import logging.handlers
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import dispatcher, security
from app.api.deps import AppState
from app.api.routes import router
from app.calendars import sync
from app.calendars.google import GoogleProvider
from app.config import Settings, load_settings
from app.db import Database, prefs
from app.llm.ollama import OllamaClient
from app.timeutil import utcnow

log = logging.getLogger("app")


def create_app(settings: Settings, ollama: OllamaClient | None = None, google: GoogleProvider | None = None,
               start_background: bool = True) -> FastAPI:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.database_url, settings.timezone)
    with db.session() as s:
        key_file = security.ensure_admin_key(s, settings.data_dir)
    if key_file:
        log.warning("First start: your dashboard login key was written to %s - log in, then delete that file.", key_file)
    st = AppState(settings=settings, db=db,
                  ollama=ollama or OllamaClient(settings.ollama_url, settings.ollama_model, settings.ollama_timeout),
                  google=google or GoogleProvider(settings.data_dir / "tokens" / "google.json", settings.google_client_file))

    async def google_sync_loop():
        while True:
            await asyncio.sleep(300)
            try:
                with db.session() as s:
                    enabled = prefs(s).google_sync_enabled
                if enabled and st.google.connected():
                    def run():
                        with db.session() as s:
                            return sync.sync_all(s, st.google, utcnow())
                    rep = await asyncio.to_thread(run)
                    if rep.errors:
                        log.warning("Google sync errors: %s", rep.errors[:3])
            except Exception:
                log.exception("Google sync loop failed")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks_ = []
        if start_background:
            tasks_.append(asyncio.create_task(dispatcher.run_forever(db, settings.dispatch_interval, settings.horizon_days)))
            tasks_.append(asyncio.create_task(google_sync_loop()))
        yield
        for t in tasks_:
            t.cancel()

    app = FastAPI(title="Personal AI Assistant", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.pa = st
    app.include_router(router)

    @app.middleware("http")
    async def security_headers(request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self'; "
                                                   "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
        return resp

    @app.exception_handler(Exception)
    async def unhandled(request, exc):  # never leak stack traces or data to the client
        log.exception("Unhandled error on %s", request.url.path)
        return JSONResponse({"detail": "Internal error"}, status_code=500)

    if settings.web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=settings.web_dir), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(settings.web_dir / "index.html")
    return app


def main() -> None:
    import uvicorn
    settings = load_settings()
    (settings.data_dir / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.handlers.RotatingFileHandler(settings.data_dir / "logs" / "server.log",
                                                                       maxBytes=1_000_000, backupCount=5, encoding="utf-8")])
    if settings.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("Listening on %s - other devices on your network can reach the login page. "
                    "Use HTTPS (e.g. Tailscale or a reverse proxy) before exposing it beyond your home network.",
                    settings.host)
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info",
                proxy_headers=False)


if __name__ == "__main__":
    main()
