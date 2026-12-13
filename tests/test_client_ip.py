"""Which address do the rate limits count? (matters behind a reverse proxy / Cloudflare Tunnel)"""

from types import SimpleNamespace

import pytest

from app.api.routes.public_chat import client_ip
from app.core.config import Settings
from tests.test_public_chat_api import chat, site  # noqa: F401  (site is a pytest fixture)


def fake_request(headers: dict[str, str], host: str = "172.18.0.5"):
    return SimpleNamespace(headers={k.lower(): v for k, v in headers.items()},
                           client=SimpleNamespace(host=host))


def settings(trust: bool) -> Settings:
    return Settings(trust_forwarded_for=trust)


def test_headers_are_ignored_unless_trusted():
    req = fake_request({"CF-Connecting-IP": "203.0.113.7", "X-Forwarded-For": "198.51.100.1"})
    assert client_ip(req, settings(False)) == "172.18.0.5"


def test_cloudflare_header_wins_when_trusted():
    req = fake_request({"CF-Connecting-IP": "203.0.113.7", "X-Forwarded-For": "1.2.3.4, 5.6.7.8"})
    assert client_ip(req, settings(True)) == "203.0.113.7"


def test_forwarded_for_uses_the_last_entry_because_the_first_is_visitor_controlled():
    # A visitor can send "X-Forwarded-For: 1.1.1.1"; our proxy then appends the real address.
    req = fake_request({"X-Forwarded-For": "1.1.1.1, 203.0.113.9"})
    assert client_ip(req, settings(True)) == "203.0.113.9"


@pytest.mark.parametrize(
    "headers",
    [
        {"CF-Connecting-IP": "not-an-ip"},
        {"X-Forwarded-For": "<script>"},
        {"X-Forwarded-For": ""},
        {},
    ],
)
def test_garbage_or_missing_headers_fall_back_to_the_socket_address(headers):
    assert client_ip(fake_request(headers), settings(True)) == "172.18.0.5"


def test_ipv6_is_normalised():
    req = fake_request({"CF-Connecting-IP": "2001:DB8:0:0:0:0:0:1"})
    assert client_ip(req, settings(True)) == "2001:db8::1"


def test_visitors_behind_one_proxy_get_separate_limits(client, settings, site):  # noqa: F811
    """The whole point: two visitors share the proxy's socket address but not the limit."""
    settings.trust_forwarded_for = True
    settings.rate_limit_ip_per_minute = 2
    a = {"headers": {"CF-Connecting-IP": "203.0.113.1"}}
    b = {"headers": {"CF-Connecting-IP": "203.0.113.2"}}
    assert [chat(client, site, **a).status_code for _ in range(3)] == [200, 200, 429]
    assert chat(client, site, **b).status_code == 200
