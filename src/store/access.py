"""Who may open what. Never stored: read from paid orders and live subscriptions each time,
so a refund or an ended subscription closes access with nothing else to update. Orders and
subscriptions paid with the payment service's test keys (`test`) open nothing."""

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Order, OrderItem, Plan, PlanProduct, Product, Subscription, utcnow

NO_ACCESS = ("incomplete", "incomplete_expired")
RENEWING = ("active", "past_due")


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    from datetime import UTC

    return value if value.tzinfo else value.replace(tzinfo=UTC)


def sub_open(sub: Subscription, now: datetime | None = None) -> bool:
    """Same rule as the payment service: paid at least once and the period has not ended.
    Never when paid with the payment service's test keys (no real money): since the switch to
    real Atmos keys (2026-12-20) test payments open nothing."""
    if sub.test is True:
        return False
    end = as_utc(sub.current_period_end)
    return sub.status not in NO_ACCESS and end is not None and end > (now or utcnow())


@dataclass
class Access:
    bought: set[int] = field(default_factory=set)
    via_plan: set[int] = field(default_factory=set)
    all_digital: bool = False
    open_plans: list[int] = field(default_factory=list)

    def can_open(self, product: Product) -> bool:
        if product.id in self.bought:
            return True
        if product.kind == "physical":
            return False
        return self.all_digital or product.id in self.via_plan

    def how(self, product: Product) -> str | None:
        """'bought', 'plan' or None."""
        if product.id in self.bought:
            return "bought"
        if product.kind != "physical" and (self.all_digital or product.id in self.via_plan):
            return "plan"
        return None


async def access_for(session: AsyncSession, buyer_id: int | None) -> Access:
    acc = Access()
    if buyer_id is None:
        return acc
    acc.bought = set(
        (
            await session.scalars(
                select(OrderItem.product_id)
                .join(Order, Order.id == OrderItem.order_id)
                .where(
                    Order.buyer_id == buyer_id,
                    Order.status == "paid",
                    Order.test.is_not(True),  # a test payment opens nothing
                )
            )
        ).all()
    )
    subs = (
        await session.scalars(select(Subscription).where(Subscription.buyer_id == buyer_id))
    ).all()
    plan_ids = [s.plan_id for s in subs if sub_open(s)]
    if not plan_ids:
        return acc
    acc.open_plans = plan_ids
    plans = (await session.scalars(select(Plan).where(Plan.id.in_(plan_ids)))).all()
    if any(p.includes_all for p in plans):
        acc.all_digital = True
    acc.via_plan = set(
        (
            await session.scalars(
                select(PlanProduct.product_id).where(PlanProduct.plan_id.in_(plan_ids))
            )
        ).all()
    )
    return acc


async def plans_with_product(session: AsyncSession, product: Product) -> list[Plan]:
    """Live plans that open this product."""
    if product.kind == "physical":
        return []
    rows = (
        await session.scalars(
            select(Plan)
            .outerjoin(
                PlanProduct,
                (PlanProduct.plan_id == Plan.id) & (PlanProduct.product_id == product.id),
            )
            .where(Plan.status == "live")
            .where(Plan.includes_all.is_(True) | PlanProduct.product_id.is_not(None))
            .order_by(Plan.sort, Plan.price_uzs)
        )
    ).all()
    return list(rows)
