"""Order and subscription state changes, from webhooks or from asking the payment service."""

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditLog, Buyer, Order, OrderItem, Plan, Product, Subscription, Variant, utcnow
from .payments import PaymentError

log = logging.getLogger("store.orders")


def audit(session: AsyncSession, action: str, target: str | None, **details: Any) -> None:
    session.add(
        AuditLog(action=action, target=target, details=json.dumps(details, ensure_ascii=False))
    )


def parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


async def take_stock(session: AsyncSession, order: Order) -> None:
    """Paid: lower the counted stock of physical items (never below zero)."""
    items = (await session.scalars(select(OrderItem).where(OrderItem.order_id == order.id))).all()
    for item in items:
        if item.variant_id is not None:
            v = await session.get(Variant, item.variant_id)
            if v is not None and v.stock is not None:
                if v.stock < item.qty:
                    log.warning("order %s oversold variant %s", order.id, v.id)
                v.stock = max(0, v.stock - item.qty)
            continue
        p = await session.get(Product, item.product_id)
        if p is not None and p.kind == "physical" and p.stock is not None:
            if p.stock < item.qty:
                log.warning("order %s oversold product %s", order.id, p.id)
            p.stock = max(0, p.stock - item.qty)


async def mark_paid(session: AsyncSession, order: Order, payment_id: str | None) -> bool:
    """Pending, failed or canceled -> paid (a late payment still counts). True if it changed."""
    if order.status in ("paid", "refunded"):
        if payment_id and not order.payment_id:
            order.payment_id = payment_id
        return False
    order.status = "paid"
    order.paid_at = utcnow()
    order.payment_id = payment_id or order.payment_id
    if order.needs_delivery and order.fulfillment is None:
        order.fulfillment = "new"
    await take_stock(session, order)
    audit(session, "order.paid", f"order-{order.id}", payment_id=payment_id)
    return True


def test_flag(obj: dict[str, Any]) -> bool | None:
    """The payment service's `test` marker on an object, or None when it does not say."""
    value = obj.get("test")
    return value if isinstance(value, bool) else None


def note_test(row: Order | Subscription, obj: dict[str, Any]) -> None:
    flag = test_flag(obj)
    if flag is not None:
        row.test = flag


def mark_closed(order: Order, status: str) -> bool:
    """pending -> canceled or failed. A paid order is never closed this way."""
    if order.status != "pending":
        return False
    order.status = status
    return True


async def apply_checkout(session: AsyncSession, order: Order, cs: dict[str, Any]) -> None:
    """Bring an order in line with its checkout session as the payment service reports it."""
    note_test(order, cs)
    status = cs.get("status")
    if status == "completed":
        await mark_paid(session, order, cs.get("payment_id"))
    elif status == "expired":
        mark_closed(order, "canceled")


async def order_for_session(session: AsyncSession, obj: dict[str, Any]) -> Order | None:
    cs_id = obj.get("checkout_session_id") or (
        obj.get("id") if obj.get("object") == "checkout_session" else None
    )
    if cs_id:
        order = await session.scalar(select(Order).where(Order.checkout_session_id == cs_id))
        if order is not None:
            return order
    ref = obj.get("client_reference_id") or ""
    if isinstance(ref, str) and ref.startswith("order-") and ref[6:].isdigit():
        return await session.get(Order, int(ref[6:]))
    return None


async def apply_subscription(session: AsyncSession, obj: dict[str, Any]) -> Subscription | None:
    """Create or update our copy of a payment-service subscription."""
    sub_id = obj.get("id")
    if not isinstance(sub_id, str) or not sub_id:
        return None
    sub = await session.scalar(
        select(Subscription).where(Subscription.payment_subscription_id == sub_id)
    )
    if sub is None:
        meta = obj.get("metadata") or {}
        plan_id, buyer_id = str(meta.get("plan_id", "")), str(meta.get("buyer_id", ""))
        if not (plan_id.isdigit() and buyer_id.isdigit()):
            log.warning("subscription %s has no plan_id/buyer_id metadata", sub_id)
            return None
        plan = await session.get(Plan, int(plan_id))
        buyer = await session.get(Buyer, int(buyer_id))
        if plan is None or buyer is None:
            log.warning("subscription %s names an unknown plan or buyer", sub_id)
            return None
        sub = Subscription(buyer_id=buyer.id, plan_id=plan.id, payment_subscription_id=sub_id)
        session.add(sub)
    before = sub.status
    note_test(sub, obj)
    sub.status = str(obj.get("status") or sub.status or "incomplete")
    amount = obj.get("amount")
    if isinstance(amount, int):
        sub.amount_uzs = amount // 100
    end = parse_ts(obj.get("current_period_end"))
    if end is not None:
        sub.current_period_end = end
    sub.canceled_at = parse_ts(obj.get("canceled_at")) or sub.canceled_at
    await session.flush()
    if before != sub.status:
        audit(session, "subscription." + sub.status, sub_id, buyer_id=sub.buyer_id)
    return sub


async def resolve_unknown_tests(svc: Any, limit: int = 100) -> int:
    """Ask the payment service whether paid orders and subscriptions with no test marker yet
    were test payments. Returns how many got an answer. Safe to run again and again."""
    done = 0
    async with svc.maker() as session:
        orders = (
            await session.scalars(
                select(Order)
                .where(
                    Order.test.is_(None),
                    Order.status.in_(("paid", "refunded")),
                    Order.checkout_session_id.is_not(None),
                )
                .order_by(Order.id.desc())
                .limit(limit)
            )
        ).all()
        subs = (
            await session.scalars(
                select(Subscription)
                .where(Subscription.test.is_(None))
                .order_by(Subscription.created_at.desc())
                .limit(limit)
            )
        ).all()
    for order in orders:
        try:
            cs = await svc.payments.checkout(order.checkout_session_id)
        except PaymentError as exc:
            log.warning("test marker of order %s: %s", order.id, exc)
            continue
        flag = test_flag(cs)
        if flag is None:
            continue  # not reported for this one (yet): try it again next run
        async with svc.maker() as session:
            row = await session.get(Order, order.id)
            if row is not None and row.test is None:
                row.test = flag
                await session.commit()
                done += 1
    for sub in subs:
        try:
            obj = await svc.payments.subscription(sub.payment_subscription_id)
        except PaymentError as exc:
            log.warning("test marker of subscription %s: %s", sub.id, exc)
            continue
        flag = test_flag(obj)
        if flag is None:
            continue
        async with svc.maker() as session:
            row = await session.get(Subscription, sub.id)
            if row is not None and row.test is None:
                row.test = flag
                await session.commit()
                done += 1
    return done
