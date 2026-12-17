"""Payment service webhooks (API v2 events): POST /hooks/payments.

Every event is checked against PAYMENT_WEBHOOK_SECRET and handled once (its id is kept).
Answer 2xx only when the event is handled, so the payment service retries anything else.
"""

import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .models import Order, WebhookEvent
from .orders import apply_subscription, mark_closed, mark_paid, note_test, order_for_session
from .payments import webhook_ok

log = logging.getLogger("store.hooks")
MAX_BODY = 512 * 1024


def register(app: FastAPI) -> None:
    @app.post("/hooks/payments", include_in_schema=False)
    async def payment_event(request: Request) -> JSONResponse:
        svc = request.app.state.services
        s = svc.settings
        body = await request.body()
        if len(body) > MAX_BODY:
            return JSONResponse({"error": "too large"}, status_code=413)
        if not webhook_ok(
            s.payment_webhook_secret.get_secret_value(),
            request.headers.get("promtchi-signature"),
            body,
            s.webhook_tolerance_seconds,
        ):
            return JSONResponse({"error": "bad signature"}, status_code=401)
        try:
            event = json.loads(body)
            event_id, type_ = str(event["id"]), str(event["type"])
            obj = event["data"]["object"]
            assert isinstance(obj, dict)
        except (ValueError, KeyError, TypeError, AssertionError):
            return JSONResponse({"error": "bad event"}, status_code=400)

        async with svc.maker() as session:
            if await session.get(WebhookEvent, event_id):
                return JSONResponse({"ok": True, "duplicate": True})
            session.add(WebhookEvent(id=event_id, type=type_))
            try:
                await session.flush()
            except IntegrityError:  # the same event arrived twice at once
                await session.rollback()
                return JSONResponse({"ok": True, "duplicate": True})

            if type_ in ("checkout.completed", "payment.succeeded"):
                if obj.get("mode") == "subscription" or obj.get("subscription_id"):
                    pass  # subscription.* events carry what matters
                else:
                    order = await order_for_session(session, obj)
                    if order is not None:
                        note_test(order, obj)
                        await mark_paid(
                            session,
                            order,
                            obj.get("payment_id")
                            or (obj.get("id") if obj.get("object") == "payment" else None),
                        )
            elif type_ == "checkout.expired" and obj.get("mode") == "payment":
                order = await order_for_session(session, obj)
                if order is not None:
                    mark_closed(order, "canceled")
            elif type_ == "payment.refunded":
                order = await session.scalar(
                    select(Order).where(Order.payment_id == str(obj.get("id")))
                )
                if order is None:
                    order = await order_for_session(session, obj)
                if order is not None and order.status == "paid":
                    order.status = "refunded"
            elif type_.startswith("subscription."):
                await apply_subscription(session, obj)
            await session.commit()
        log.info("payment event %s %s handled", event_id, type_)
        return JSONResponse({"ok": True})
