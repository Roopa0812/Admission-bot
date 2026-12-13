"""JWT access/refresh tokens for institution staff (Phase 8).

* HS256, signed with a key DERIVED from SECRET_KEY (so it differs from the visitor session key).
* access token: short life (default 30 min), sent as  Authorization: Bearer <token>
* refresh token: longer life (default 7 days), only accepted by POST /auth/refresh
* "pv" claim: a fingerprint of the password hash, so changing a password signs everyone out.
* Authorisation never trusts the role inside the token: the user is re-read from the database on
  every request, so deactivating a user or changing a role takes effect immediately.
"""

import hashlib
import hmac
import time
import uuid

import jwt

from app.db.models import User

ISSUER = "admission-bot"


def _key(secret_key: str) -> str:
    return hmac.new(secret_key.encode(), b"staff-jwt-v1", hashlib.sha256).hexdigest()


def password_fingerprint(user: User) -> str:
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:12]


class AuthError(Exception):
    def __init__(self, message: str = "Invalid or expired token"):
        super().__init__(message)
        self.message = message


def issue(user: User, kind: str, ttl_seconds: int, secret_key: str) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "sub": str(user.id),
        "tid": str(user.tenant_id),
        "typ": kind,  # "access" or "refresh"
        "pv": password_fingerprint(user),
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(claims, _key(secret_key), algorithm="HS256")


def decode(token: str, kind: str, secret_key: str) -> dict:
    try:
        claims = jwt.decode(
            token,
            _key(secret_key),
            algorithms=["HS256"],  # never accept "none" or other algorithms
            issuer=ISSUER,
            options={"require": ["exp", "sub", "tid", "typ", "pv"]},
        )
        uuid.UUID(claims["sub"])
        uuid.UUID(claims["tid"])
    except (jwt.PyJWTError, ValueError, KeyError) as e:
        raise AuthError() from e
    if claims["typ"] != kind:
        raise AuthError()
    return claims
