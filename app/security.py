"""Password hashing and signed session tokens (stdlib only)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), _ITERATIONS)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = (stored or "").split("$", 1)
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt.encode("utf-8"), _ITERATIONS)
    return hmac.compare_digest(dk.hex(), expected)


def sign_session(secret: str, role: str, days=7) -> str:
    exp = int(time.time()) + days * 86400
    payload = f"{role}.{exp}.{secrets.token_hex(8)}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}.{sig}".encode("utf-8")).decode("ascii")


def parse_session(secret: str, token: str):
    try:
        raw = base64.urlsafe_b64decode((token or "").encode("ascii")).decode("utf-8")
        payload, sig = raw.rsplit(".", 1)
        expected = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        role, exp, _nonce = payload.split(".")
        if role not in ("owner", "guest") or int(exp) < time.time():
            return None
        return role
    except Exception:
        return None
