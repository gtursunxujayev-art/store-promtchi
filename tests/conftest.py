import asyncio
import hashlib
import json
import os
import re
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from store import payments
from store.app import create_app
from store.config import Settings, async_database_url
from store.db import Base, make_engine

ADMIN_KEY = "admin-key"
WEBHOOK_SECRET = "whsec_test"
SIGNING = "ss_test"


class FakePayments:
    """Enough of payment.promtchi.uz API v2 for the store: sessions and subscriptions."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.sessions: dict[str, dict[str, Any]] = {}
        self.subs: dict[str, dict[str, Any]] = {}
        self.fail_create = False
        self.n = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sk_test_store"
        ts = request.headers["promtchi-timestamp"]
        path = request.url.raw_path.decode()
        want = payments.request_signature(SIGNING, ts, request.method, path, request.content)
        assert request.headers["promtchi-signature"] == want
        if request.method == "POST":
            assert request.headers.get("idempotency-key")
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, path, body))
        if request.method == "POST" and path == "/v2/checkout-sessions":
            if self.fail_create:
                return httpx.Response(
                    503, json={"error": {"code": "payments_unavailable", "message": "no"}}
                )
            self.n += 1
            cs = {
                "id": f"cs_{self.n}",
                "object": "checkout_session",
                "status": "open",
                "mode": body["mode"],
                "url": f"https://payment.test/pay/cs_{self.n}",
                "amount": body.get("amount"),
                "client_reference_id": body.get("client_reference_id"),
                "payment_id": None,
                "subscription_id": None,
                "metadata": body.get("metadata", {}),
            }
            if body["mode"] == "subscription":
                sub_id = f"sub_{self.n}"
                cs["subscription_id"] = sub_id
                self.subs[sub_id] = {
                    "id": sub_id,
                    "object": "subscription",
                    "status": "incomplete",
                    "amount": 9_900_000,
                    "current_period_end": None,
                    "canceled_at": None,
                    "metadata": body.get("metadata", {}),
                }
            self.sessions[cs["id"]] = cs
            return httpx.Response(201, json=cs)
        m = re.fullmatch(r"/v2/checkout-sessions/(\w+)", path)
        if m and request.method == "GET":
            return httpx.Response(200, json=self.sessions[m.group(1)])
        m = re.fullmatch(r"/v2/subscriptions/(\w+)", path)
        if m and request.method == "GET":
            return httpx.Response(200, json=self.subs[m.group(1)])
        m = re.fullmatch(r"/v2/subscriptions/(\w+)/cancel", path)
        if m:
            sub = self.subs[m.group(1)]
            sub["status"] = "canceled"
            sub["canceled_at"] = "2026-12-14T00:00:00+00:00"
            return httpx.Response(200, json=sub)
        return httpx.Response(404, json={"error": {"code": "not_found", "message": path}})


def db_url() -> str:
    return os.environ.get("TEST_DATABASE_URL") or "sqlite+aiosqlite:///./test-store.db"


def reset_db(url: str) -> None:
    async def go() -> None:
        engine = make_engine(async_database_url(url))
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(go())


@pytest.fixture
def fake() -> FakePayments:
    return FakePayments()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url=db_url(),
        public_base_url="https://store.test",
        payment_base_url="https://payment.test",
        payment_api_key="sk_test_store",
        payment_signing_secret=SIGNING,
        payment_webhook_secret=WEBHOOK_SECRET,
        admin_api_key=ADMIN_KEY,
        session_secret="session-secret-for-tests",
        secure_cookies=False,
        chunk_bytes=1024,
        _env_file=None,
    )


@pytest.fixture
def client(settings: Settings, fake: FakePayments) -> Iterator[TestClient]:
    reset_db(settings.database_url)
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    app = create_app(settings, http=http)
    with TestClient(app, base_url="http://testserver") as c:
        yield c


def admin(client: TestClient, method: str, path: str, **kw: Any) -> Any:
    r = client.request(method, path, headers={"Authorization": f"Bearer {ADMIN_KEY}"}, **kw)
    assert r.status_code < 300, (r.status_code, r.text)
    return r.json()


def csrf(client: TestClient) -> str:
    client.get("/")
    return client.cookies["csrf"]


def post(client: TestClient, path: str, data: dict | None = None, **kw: Any) -> httpx.Response:
    return client.post(
        path, data={"csrf": csrf(client), **(data or {})}, follow_redirects=False, **kw
    )


def register(
    client: TestClient, phone: str = "+998901234567", name: str = "Aziz"
) -> httpx.Response:
    r = post(
        client,
        "/register",
        {"name": name, "phone": phone, "password": "secret123", "password2": "secret123"},
    )
    assert r.status_code == 303, r.text
    return r


def upload(client: TestClient, data: bytes, name: str, ctype: str, public: bool = False) -> str:
    f = admin(
        client,
        "POST",
        "/api/admin/uploads",
        json={
            "filename": name,
            "content_type": ctype,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "public": public,
        },
    )
    step = f["chunk_bytes"]
    for seq in range(f["chunk_count"]):
        admin(
            client,
            "PUT",
            f"/api/admin/uploads/{f['id']}/chunks/{seq}",
            content=data[seq * step : (seq + 1) * step],
        )
    admin(client, "POST", f"/api/admin/uploads/{f['id']}/finish")
    return f["id"]


def make_product(client: TestClient, **kw: Any) -> dict:
    body = {
        "slug": "chatgpt-prompts",
        "kind": "digital",
        "name_uz": "ChatGPT promtlari",
        "price_uzs": 49000,
        "status": "live",
    }
    body.update(kw)
    if body["kind"] == "physical" and "mxik_code" not in body:
        # Merch has no agreed code; tests give it a made-up one with its package code.
        body.update(mxik_code="11111111111", package_code="1000001")
    return admin(client, "POST", "/api/admin/products", json=body)


def event(type_: str, obj: dict, event_id: str | None = None) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "id": event_id or f"evt_{time.time_ns()}",
            "object": "event",
            "type": type_,
            "data": {"object": obj},
        }
    ).encode()
    t = str(int(time.time()))
    import hmac

    v1 = hmac.new(WEBHOOK_SECRET.encode(), t.encode() + b"." + body, hashlib.sha256).hexdigest()
    return body, {"Promtchi-Signature": f"t={t},v1={v1}", "Content-Type": "application/json"}


def send_event(
    client: TestClient, type_: str, obj: dict, event_id: str | None = None
) -> httpx.Response:
    body, headers = event(type_, obj, event_id)
    return client.post("/hooks/payments", content=body, headers=headers)
