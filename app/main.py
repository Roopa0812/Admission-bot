import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.staticfiles import StaticFiles

from app.api.dashboard import mount_dashboard
from app.api.routes import (
    admin_analytics,
    admin_applications,
    admin_conversations,
    admin_settings,
    admin_sources,
    admin_users,
    admin_websites,
    auth,
    health,
    pages,
    public,
    public_apply,
    public_chat,
)
from app.api.routes.pages import CHAT_DIR
from app.core.config import get_settings, secret_key_problem
from app.services import applications

log = logging.getLogger(__name__)

DB_DOWN_MESSAGE = (
    "The service is temporarily unavailable. Please try again in a moment "
    "(if you run this yourself: is the database container running?)."
)


async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    """Postgres is down or unreachable: answer with a clear 503 instead of a hanging page."""
    log.error("Database unavailable: %s", exc.__class__.__name__)
    return JSONResponse(
        status_code=503, content={"detail": DB_DOWN_MESSAGE}, headers={"Retry-After": "10"}
    )


SECRET_KEY_HELP = (
    "Outside dev mode the app needs a long random SECRET_KEY in .env (at least 32 characters, not "
    "the placeholder from .env.example). Create one with:  "
    'python -c "import secrets; print(secrets.token_urlsafe(48))"  '
    "(PowerShell version: docs/DEPLOY.md, step 2)."
)


def check_secret_key(settings) -> None:
    """Refuse to start in production mode with a placeholder or short SECRET_KEY."""
    if settings.app_env == "dev":
        return
    problem = secret_key_problem(settings.secret_key)
    if problem:
        raise RuntimeError(f"SECRET_KEY is {problem}. {SECRET_KEY_HELP}")


async def purge_loop(minutes: int) -> None:
    """Deletes expired application drafts and submissions now and then (privacy: retention)."""
    while True:
        try:
            await asyncio.to_thread(applications.purge_now)
        except Exception:  # noqa: BLE001 - e.g. database down: keep the loop alive, try again
            log.exception("application purge failed; will retry")
        await asyncio.sleep(minutes * 60)


class RevalidatedStaticFiles(StaticFiles):
    """Chat page files (CSS/JS) are checked with the server on every load.

    Without this a browser keeps an old chat.css/chat.js for days and shows a new page with old
    styles. The files still come from the browser cache when unchanged (ETag -> 304, no download).
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    settings = get_settings()
    check_secret_key(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = None
        if settings.purge_interval_minutes > 0:
            task = asyncio.create_task(purge_loop(settings.purge_interval_minutes))
        yield
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Admission Bot", version="0.1.0", lifespan=lifespan)
    app.add_exception_handler(OperationalError, database_unavailable)
    app.add_exception_handler(PoolTimeoutError, database_unavailable)

    # CORS is permissive because no cookies are used. Which websites may embed an institution's
    # bot is enforced per tenant by the Origin allow-list in routes/public_chat.py.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(public.router)
    app.include_router(public_chat.router)
    app.include_router(admin_sources.router)
    app.include_router(admin_websites.router)
    app.include_router(auth.router)
    app.include_router(admin_users.router)
    app.include_router(admin_settings.router)
    app.include_router(admin_conversations.router)
    app.include_router(admin_analytics.router)
    app.include_router(admin_applications.router)
    app.include_router(public_apply.router)
    app.include_router(pages.router)
    chat_assets = RevalidatedStaticFiles(directory=CHAT_DIR / "assets")
    app.mount("/chat-assets", chat_assets, name="chat-assets")
    mount_dashboard(app)  # staff dashboard at /dashboard/ (if it has been built)
    return app


app = create_app()
