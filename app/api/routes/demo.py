"""Serves the demo chat page: open http://localhost:8000/demo?key=<your site key>."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["demo"], include_in_schema=False)
PAGE = Path(__file__).resolve().parents[3] / "frontend" / "demo" / "index.html"


@router.get("/demo", response_class=HTMLResponse)
def demo_page() -> str:
    if not PAGE.exists():
        raise HTTPException(status_code=404, detail="Demo page not found")
    return PAGE.read_text(encoding="utf-8")
