"""Shared helpers for website tests: a mock internet and a fake DNS."""

import ipaddress

import httpx

from app.core.config import Settings
from app.services.crawler import SafeFetcher

PUBLIC_IP = "93.184.216.34"


def fake_resolver(mapping: dict[str, list[str]] | None = None):
    table = {"localhost": ["127.0.0.1"], "internal.test": ["10.0.0.5"], **(mapping or {})}

    def resolve(host: str, port: int) -> list[str]:
        if host in table:
            return table[host]
        try:
            ipaddress.ip_address(host)
            return [host]  # an IP literal resolves to itself
        except ValueError:
            return [PUBLIC_IP]

    return resolve


def web_settings(tmp_path, **kw) -> Settings:
    values = {
        "database_url": "sqlite+pysqlite://",
        "admin_api_key": "test-admin-key",
        "upload_dir": str(tmp_path / "up"),
        "scrape_delay_seconds": 0.0,
        **kw,
    }
    return Settings(**values)


def html(title: str, body: str, head: str = "") -> str:
    return f"<html><head><title>{title}</title>{head}</head><body>{body}</body></html>"


def make_site(pages: dict[str, tuple[int, str, str] | str], robots: str | None = None, calls=None):
    """pages: path -> html string, or (status, content_type, body)."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path + (f"?{request.url.query.decode()}" if request.url.query else "")
        if calls is not None:
            calls.append(str(request.url))
        if path == "/robots.txt":
            if robots is None:
                return httpx.Response(404)
            return httpx.Response(200, text=robots, headers={"content-type": "text/plain"})
        item = pages.get(path)
        if item is None:
            return httpx.Response(404, text="nope", headers={"content-type": "text/html"})
        if isinstance(item, str):
            return httpx.Response(200, text=item, headers={"content-type": "text/html"})
        status, ctype, body = item
        return httpx.Response(status, text=body, headers={"content-type": ctype})

    return handler


def fetcher_for(settings, handler, mapping=None) -> SafeFetcher:
    return SafeFetcher(
        settings,
        transport=httpx.MockTransport(handler),
        resolver=fake_resolver(mapping),
        sleep=lambda s: None,
    )
