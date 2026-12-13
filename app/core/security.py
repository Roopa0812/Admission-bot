import os
import secrets

import bcrypt

# 12 is the safe default; tests lower it through BCRYPT_ROUNDS so they run fast.
BCRYPT_ROUNDS = int(os.environ.get("BCRYPT_ROUNDS", "12"))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode(
        "utf-8"
    )


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def new_site_key() -> str:
    """Public key embedded in the chat widget. Identifies a tenant; it is NOT a secret."""
    return "pk_" + secrets.token_urlsafe(18)
