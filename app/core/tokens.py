"""Signed, expiring session tokens for anonymous visitors (no database column needed).

Token = v1.<payload>.<signature>; payload holds session id, tenant id and expiry; the signature is
HMAC-SHA256 with SECRET_KEY. A token from one institution is rejected by another.
"""

import base64
import hashlib
import hmac
import json
import time
import uuid


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload_b64: str, secret: str) -> str:
    return _b64(hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).digest())


def issue_token(session_id: uuid.UUID, tenant_id: uuid.UUID, secret: str, ttl_seconds: int) -> str:
    payload = _b64(
        json.dumps(
            {"s": str(session_id), "t": str(tenant_id), "e": int(time.time()) + ttl_seconds}
        ).encode()
    )
    return f"v1.{payload}.{_sign(payload, secret)}"


class TokenError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def verify_token(token: str, tenant_id: uuid.UUID, secret: str) -> uuid.UUID:
    """Return the session id, or raise TokenError (invalid / tampered / expired / wrong tenant)."""
    try:
        version, payload, sig = token.split(".")
        if version != "v1" or not hmac.compare_digest(sig, _sign(payload, secret)):
            raise ValueError
        data = json.loads(_unb64(payload))
        session_id, token_tenant, expires = uuid.UUID(data["s"]), data["t"], int(data["e"])
    except Exception as e:  # noqa: BLE001 - any malformed token is simply invalid
        raise TokenError("Invalid session token") from e
    if token_tenant != str(tenant_id):
        raise TokenError("Invalid session token")
    if expires < time.time():
        raise TokenError("Session expired. Please start a new chat.")
    return session_id


# --- Phase 7: application tokens -------------------------------------------------------------
# Same idea as the chat session token, but a different version tag ("a1") and a different signing
# key, so a chat token can never be used as an application token or the other way round.
def _app_key(secret: str) -> str:
    return secret + ":application-token-v1"


def issue_application_token(
    application_id: uuid.UUID, tenant_id: uuid.UUID, secret: str, ttl_seconds: int
) -> str:
    payload = _b64(
        json.dumps(
            {"a": str(application_id), "t": str(tenant_id), "e": int(time.time()) + ttl_seconds}
        ).encode()
    )
    return f"a1.{payload}.{_sign(payload, _app_key(secret))}"


def verify_application_token(token: str, tenant_id: uuid.UUID, secret: str) -> uuid.UUID:
    """Return the application id, or raise TokenError (invalid, tampered, expired, other tenant)."""
    try:
        version, payload, sig = token.split(".")
        if version != "a1" or not hmac.compare_digest(sig, _sign(payload, _app_key(secret))):
            raise ValueError
        data = json.loads(_unb64(payload))
        application_id, token_tenant, expires = uuid.UUID(data["a"]), data["t"], int(data["e"])
    except Exception as e:  # noqa: BLE001 - any malformed token is simply invalid
        raise TokenError("Invalid application link") from e
    if token_tenant != str(tenant_id):
        raise TokenError("Invalid application link")
    if expires < time.time():
        raise TokenError("This application link has expired. Please start a new application.")
    return application_id
