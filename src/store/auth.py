"""Buyer passwords, signed cookies (session, cart, CSRF) and the login limiter."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any

PBKDF2_ITERATIONS = 310_000
SESSION_COOKIE = "sid"
CART_COOKIE = "cart"
CSRF_COOKIE = "csrf"
PHONE = re.compile(r"^\+998\d{9}$")


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    given = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations)).hex()
    return hmac.compare_digest(given, digest)


def normalize_phone(raw: str | None) -> str | None:
    """+998 90 123-45-67, 998901234567 or 901234567 -> +998901234567; None when it is not one."""
    digits = "".join(c for c in (raw or "") if c.isdigit())
    if len(digits) == 9:
        digits = "998" + digits
    phone = "+" + digits
    return phone if PHONE.match(phone) else None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(secret: str, purpose: str, payload: Any) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = hmac.new(secret.encode(), f"{purpose}.{body}".encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def unsign(secret: str, purpose: str, token: str | None) -> Any:
    """The payload of a token we signed for `purpose`, or None."""
    if not token or "." not in token:
        return None
    body, mac = token.rsplit(".", 1)
    good = hmac.new(secret.encode(), f"{purpose}.{body}".encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(mac), good):
            return None
        return json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None


def session_token(secret: str, buyer_id: int, version: int, days: int) -> str:
    return sign(
        secret, "session", {"b": buyer_id, "v": version, "e": int(time.time()) + days * 86400}
    )


def read_session(secret: str, token: str | None) -> tuple[int, int] | None:
    """(buyer id, session version) of a valid, unexpired session cookie."""
    data = unsign(secret, "session", token)
    if not isinstance(data, dict) or data.get("e", 0) < time.time():
        return None
    b, v = data.get("b"), data.get("v")
    return (b, v) if isinstance(b, int) and isinstance(v, int) else None


def new_csrf() -> str:
    return secrets.token_urlsafe(24)


class LoginLimiter:
    """Wrong passwords per key (phone or IP) in a sliding window. In memory: one replica."""

    def __init__(self, max_failures: int, window_seconds: int) -> None:
        self.max = max_failures
        self.window = window_seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def _trim(self, key: str) -> deque[float]:
        q = self.hits[key]
        now = time.monotonic()
        while q and now - q[0] >= self.window:
            q.popleft()
        return q

    def blocked(self, *keys: str) -> bool:
        return any(len(self._trim(k)) >= self.max for k in keys)

    def fail(self, *keys: str) -> None:
        for k in keys:
            self._trim(k).append(time.monotonic())

    def clear(self, key: str) -> None:
        self.hits.pop(key, None)
