"""Proof that an institution owns a website, before we crawl it.

Anyone could otherwise type a competitor's (or a stranger's) address and make our server fetch it.
The token is derived from SECRET_KEY, so it needs no database column and cannot be guessed:

    token = HMAC(SECRET_KEY, "tenant_id:domain")[:32]

Prove ownership in ONE of two ways:
  1. a file   https://<domain>/.well-known/admissionbot-verify.txt   containing the token
  2. a tag    <meta name="admissionbot-verification" content="<token>">  on the home page

Verified domains are stored in tenant.settings["domains"]. Subdomains are separate domains.
"""

import hashlib
import hmac
import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import Tenant
from app.rag.htmltext import extract
from app.services.crawler import FetchError, SafeFetcher, domain_of

VERIFY_PATH = "/.well-known/admissionbot-verify.txt"
META_NAME = "admissionbot-verification"
_DOMAIN = re.compile(
    r"^[a-z0-9]([a-z0-9\-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9\-]*[a-z0-9])?)*(:\d{2,5})?$"
)


class DomainError(Exception):
    pass


def normalize_domain(value: str) -> str:
    domain = domain_of((value or "").strip().lower())
    if not domain or len(domain) > 253 or not _DOMAIN.match(domain):
        raise DomainError("That does not look like a valid domain name.")
    return domain


def verification_token(secret_key: str, tenant_id, domain: str) -> str:
    msg = f"{tenant_id}:{domain}".encode()
    return hmac.new(secret_key.encode(), msg, hashlib.sha256).hexdigest()[:32]


def domains_of(tenant: Tenant) -> dict[str, dict]:
    return dict((tenant.settings or {}).get("domains", {}))


def is_verified(tenant: Tenant, url_or_domain: str) -> bool:
    return bool(domains_of(tenant).get(domain_of(url_or_domain), {}).get("verified"))


def _save(db: Session, tenant: Tenant, domains: dict) -> None:
    tenant.settings = {**(tenant.settings or {}), "domains": domains}  # reassign: JSON column
    db.commit()


def add_domain(db: Session, tenant: Tenant, value: str, settings: Settings) -> dict:
    domain = normalize_domain(value)
    domains = domains_of(tenant)
    domains.setdefault(domain, {"verified": False})
    _save(db, tenant, domains)
    return describe(tenant, domain, settings)


def describe(tenant: Tenant, domain: str, settings: Settings) -> dict:
    token = verification_token(settings.secret_key, tenant.id, domain)
    entry = domains_of(tenant).get(domain, {})
    return {
        "domain": domain,
        "verified": bool(entry.get("verified")),
        "verified_at": entry.get("verified_at"),
        "token": token,
        "instructions": {
            "file": {"url_path": VERIFY_PATH, "content": token},
            "meta_tag": f'<meta name="{META_NAME}" content="{token}">',
        },
    }


def verify_domain(
    db: Session, tenant: Tenant, value: str, settings: Settings, fetcher: SafeFetcher
) -> tuple[bool, str]:
    domain = normalize_domain(value)
    token = verification_token(settings.secret_key, tenant.id, domain)
    schemes = ("http", "https") if ":" in domain else ("https", "http")
    method, problems = None, []
    for scheme in schemes:
        base = f"{scheme}://{domain}"
        try:
            res = fetcher.fetch(
                base + VERIFY_PATH, accept=("text/", "octet-stream"), max_bytes=10_000
            )
            if res.status == 200 and hmac.compare_digest(res.text.strip()[:64], token):
                method = "file"
                break
            problems.append(f"{scheme}: file not found or wrong content")
            home = fetcher.fetch(base + "/")
            found = extract(home.text).meta.get(META_NAME, "").strip() if home.status == 200 else ""
            if found and hmac.compare_digest(found, token):
                method = "meta"
                break
            problems.append(f"{scheme}: meta tag not found")
        except FetchError as e:
            problems.append(f"{scheme}: {e}")
    if method is None:
        return False, "Verification failed. " + "; ".join(problems)
    domains = domains_of(tenant)
    domains[domain] = {
        "verified": True,
        "verified_at": datetime.now(UTC).isoformat(),
        "method": method,
    }
    _save(db, tenant, domains)
    return True, f"Domain verified using the {method}."
