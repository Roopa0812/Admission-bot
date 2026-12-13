"""Pages for website visitors: the hosted chat page and the one-line embeddable widget.

    /chat?key=pk_...   hosted chat page (also /demo, the old address)
    /widget.js         loader that puts a chat bubble on an institution's own website

Who may embed the chat in an iframe is decided by the browser from the page's
`Content-Security-Policy: frame-ancestors ...` header, built per institution from the "allowed
websites" list in the dashboard settings. Other websites simply cannot show the chat.
"""

import logging
import re
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.models import Tenant
from app.db.session import get_db

log = logging.getLogger(__name__)
router = APIRouter(tags=["pages"], include_in_schema=False)

FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
CHAT_DIR = FRONTEND / "chat"
WIDGET_FILE = FRONTEND / "widget" / "widget.js"

KEY_RE = re.compile(r"^pk_[A-Za-z0-9_-]{8,128}$")
ORIGIN_RE = re.compile(r"^https?://[a-z0-9.\-]+(:\d{1,5})?$")
DEV_ANCESTORS = ("http://localhost:*", "http://127.0.0.1:*", "https://localhost:*")


def frame_ancestors(tenant: Tenant | None, settings: Settings) -> str:
    """Websites allowed to show this institution's chat in an iframe."""
    sources = ["'self'"]
    if settings.app_env == "dev":
        sources += DEV_ANCESTORS  # same rule as the API's dev-mode origin check
    for origin in (tenant.allowed_domains or []) if tenant else []:
        origin = origin.strip().rstrip("/").lower()
        if ORIGIN_RE.match(origin):  # never put free text into a header
            sources.append(origin)
    return " ".join(dict.fromkeys(sources))


def chat_headers(ancestors: str) -> dict[str, str]:
    return {
        "Content-Security-Policy": (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; "
            f"frame-ancestors {ancestors}"
        ),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-cache",
    }


@router.get("/chat", response_class=HTMLResponse)
@router.get("/demo", response_class=HTMLResponse)
def chat_page(
    key: str | None = Query(default=None, max_length=200),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    tenant = None
    if key and KEY_RE.match(key):
        try:
            tenant = db.scalar(select(Tenant).where(Tenant.site_key == key, Tenant.is_active))
        except (OperationalError, PoolTimeoutError):
            # Database down: still serve the page; it explains the problem to the visitor.
            log.error("Database unavailable while serving the chat page")
    html = (CHAT_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html, headers=chat_headers(frame_ancestors(tenant, settings)))


@router.get("/widget.js")
def widget_script() -> Response:
    return Response(
        WIDGET_FILE.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "cross-origin",
        },
    )
