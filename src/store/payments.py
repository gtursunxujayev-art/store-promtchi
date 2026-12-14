"""Client of the payment service's API v2 (payment.promtchi.uz), and its webhook signature.

Requests are signed as the API asks: `Authorization: Bearer <key>`, `Promtchi-Timestamp`, and
`Promtchi-Signature: v1=<HMAC-SHA256 of "<ts>.<METHOD>.<path>.<body>">` with the signing secret.
Every POST carries an `Idempotency-Key`, so a retried request never makes a second session.
"""

import hashlib
import hmac
import json
import time
from typing import Any

import httpx


class PaymentError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


def request_signature(secret: str, ts: str, method: str, path: str, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{ts}.{method}.{path}.".encode() + body, hashlib.sha256)
    return "v1=" + mac.hexdigest()


def webhook_ok(secret: str, header: str | None, body: bytes, tolerance: int) -> bool:
    """`Promtchi-Signature: t=<unix>,v1=<hex>`: HMAC-SHA256 of `<t>.<body>` with our webhook
    secret, and t within `tolerance` seconds of now."""
    if not secret or not header:
        return False
    parts = dict(p.strip().partition("=")[::2] for p in header.split(",") if "=" in p)
    t = parts.get("t", "")
    if not t.isdigit() or abs(time.time() - int(t)) > tolerance:
        return False
    expected = hmac.new(secret.encode(), t.encode() + b"." + body, hashlib.sha256).hexdigest()
    given = [
        v.strip()
        for k, v in (p.strip().partition("=")[::2] for p in header.split(","))
        if k == "v1"
    ]
    return any(hmac.compare_digest(expected, g) for g in given)


class PaymentClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        signing_secret: str,
        timeout: float = 20.0,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.api_key = api_key
        self.secret = signing_secret
        self.http = http or httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def _call(
        self, method: str, path: str, body: dict | None = None, idempotency_key: str | None = None
    ) -> dict[str, Any]:
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        ts = str(int(time.time()))
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Promtchi-Timestamp": ts,
            "Promtchi-Signature": request_signature(self.secret, ts, method, path, raw),
        }
        if raw:
            headers["Content-Type"] = "application/json"
        if method == "POST":
            headers["Idempotency-Key"] = (
                idempotency_key or hashlib.sha256(raw + path.encode()).hexdigest()[:64]
            )
        try:
            r = await self.http.request(method, self.base + path, content=raw, headers=headers)
        except httpx.HTTPError as exc:
            raise PaymentError(0, "network_error", f"{type(exc).__name__}: {exc}") from exc
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            err = err if isinstance(err, dict) else {}
            raise PaymentError(
                r.status_code,
                str(err.get("code", "http_error")),
                str(err.get("message", r.text[:300])),
            )
        return data

    async def create_checkout(self, body: dict, idempotency_key: str) -> dict[str, Any]:
        return await self._call("POST", "/v2/checkout-sessions", body, idempotency_key)

    async def checkout(self, session_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/v2/checkout-sessions/{session_id}")

    async def subscription(self, sub_id: str) -> dict[str, Any]:
        return await self._call("GET", f"/v2/subscriptions/{sub_id}")

    async def cancel_subscription(self, sub_id: str) -> dict[str, Any]:
        return await self._call(
            "POST", f"/v2/subscriptions/{sub_id}/cancel", None, f"cancel-{sub_id}"
        )
