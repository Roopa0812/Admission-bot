"""Serves the staff dashboard (React, built with Vite) at /dashboard/.

The built files live in frontend/dashboard/dist (run `npm run build` there to rebuild them).
They are served by this same app, so the browser talks to one origin: no CORS setup, no second
server to run. If the folder does not exist the API still works; only /dashboard is missing.
"""

from pathlib import Path

from fastapi import FastAPI
from starlette.staticfiles import StaticFiles

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dashboard" / "dist"

# The dashboard only talks to its own origin and loads nothing from elsewhere.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def is_asset_path(path: str) -> bool:
    """Starlette passes OS-style paths (backslashes on Windows), so normalise before comparing."""
    return path.replace("\\", "/").lstrip("/").startswith("assets/")


class DashboardFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers.update(SECURITY_HEADERS)
        if is_asset_path(path):  # file names contain a content hash: cache for a year
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


def mount_dashboard(app: FastAPI, dist: Path = DIST) -> bool:
    if not (dist / "index.html").is_file():
        return False
    app.mount("/dashboard", DashboardFiles(directory=dist, html=True), name="dashboard")
    return True
