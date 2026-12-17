"""promtchi store: the FastAPI app (storefront, buyer accounts, payment webhooks, admin API)."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from . import admin_api, hooks, web
from .auth import LoginLimiter
from .config import Settings, get_settings
from .db import make_engine, make_sessionmaker
from .orders import resolve_unknown_tests
from .payments import PaymentClient

log = logging.getLogger("store")
HERE = Path(__file__).parent


@dataclass
class Services:
    settings: Settings
    engine: AsyncEngine
    maker: async_sessionmaker[AsyncSession]
    payments: PaymentClient
    limiter: LoginLimiter


def create_app(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings.async_database_url)
    services = Services(
        settings=settings,
        engine=engine,
        maker=make_sessionmaker(engine),
        payments=PaymentClient(
            settings.payment_base_url,
            settings.payment_api_key.get_secret_value(),
            settings.payment_signing_secret.get_secret_value(),
            settings.payment_timeout_seconds,
            http=http,
        ),
        limiter=LoginLimiter(settings.login_max_failures, settings.login_window_minutes * 60),
    )
    if not settings.session_secret.get_secret_value():
        log.warning("SESSION_SECRET is not set: buyer sign-in is off until it is")

    async def test_marker_loop() -> None:
        """Hourly: learn from the payment service which paid orders were test payments."""
        await asyncio.sleep(20)
        while True:
            try:
                n = await resolve_unknown_tests(services)
                if n:
                    log.info("test marker learned for %s orders/subscriptions", n)
            except Exception:  # never let this loop die
                log.exception("test marker check failed")
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(test_marker_loop()) if settings.payments_ready else None
        yield
        if task is not None:
            task.cancel()
        await services.payments.aclose()
        await engine.dispose()

    app = FastAPI(title="promtchi store", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.services = services
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.get("/health", include_in_schema=False)
    async def health() -> JSONResponse:
        try:
            async with services.maker() as session:
                await session.execute(text("select 1"))
            db = True
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            log.error("health: database check failed: %s", exc)
            db = False
        body = {"ok": db, "database": db, "missing": settings.missing}
        return JSONResponse(body, status_code=200 if db else 503)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        pay = settings.payment_base_url.rstrip("/")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; font-src 'self'; frame-src https:; object-src 'none'; "
            f"base-uri 'self'; frame-ancestors 'none'; form-action 'self' {pay}",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith(("/account", "/library", "/orders", "/api/")):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    web.register(app)
    hooks.register(app)
    admin_api.register(app)
    return app


def app_factory() -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    return create_app()
