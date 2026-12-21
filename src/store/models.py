"""Tables of the store. One shop (promtchi's own), so rows are not keyed by a tenant.

Normal form: names and texts live once on their row (uz and ru columns side by side), order lines
keep a snapshot of name and price because those are facts of the sale, and access is never
stored: it is read from paid orders and live subscriptions (see access.py).
"""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

KINDS = ("digital", "course", "physical")
PRODUCT_STATUSES = ("draft", "live", "hidden", "archived")
PLAN_STATUSES = ("draft", "live", "hidden", "archived")
ORDER_STATUSES = ("pending", "paid", "failed", "canceled", "refunded")
FULFILLMENT = ("new", "packing", "shipped", "delivered", "canceled")


def utcnow() -> datetime:
    return datetime.now(UTC)


def _ts(**kw) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, **kw)


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name_uz: Mapped[str] = mapped_column(String(120))
    name_ru: Mapped[str | None] = mapped_column(String(120))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


class StoredFile(Base):
    """An uploaded file. Its bytes are in file_chunks, so the daily database backup covers it."""

    __tablename__ = "files"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    # Public files (cover and gallery images) are served to anyone; the rest only to buyers.
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    # uploading -> ready once every chunk is in and the hash matches.
    status: Mapped[str] = mapped_column(String(16), default="uploading")
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()


class FileChunk(Base):
    __tablename__ = "file_chunks"

    file_id: Mapped[str] = mapped_column(
        ForeignKey("files.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    # digital: downloadable files (prompt PDFs, skills); course: lessons (+ files);
    # physical: merch, shipped to an address.
    kind: Mapped[str] = mapped_column(String(16))
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="draft")
    name_uz: Mapped[str] = mapped_column(String(200))
    name_ru: Mapped[str | None] = mapped_column(String(200))
    summary_uz: Mapped[str] = mapped_column(Text, default="")
    summary_ru: Mapped[str | None] = mapped_column(Text)
    description_uz: Mapped[str] = mapped_column(Text, default="")
    description_ru: Mapped[str | None] = mapped_column(Text)
    # One point per line.
    features_uz: Mapped[str] = mapped_column(Text, default="")
    features_ru: Mapped[str | None] = mapped_column(Text)
    price_uzs: Mapped[int] = mapped_column(BigInteger, default=0)
    old_price_uzs: Mapped[int | None] = mapped_column(BigInteger)
    # Physical products without variants: pieces left (None = not counted).
    stock: Mapped[int | None] = mapped_column(Integer)
    cover_file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id", ondelete="SET NULL"))
    # Tax classifier code on the receipt (17 digits) and its package code. None: the code of
    # the product's kind (mxik.py); merch has none, so it needs its own before it can be sold.
    mxik_code: Mapped[str | None] = mapped_column(String(17))
    package_code: Mapped[str | None] = mapped_column(String(20))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts(onupdate=utcnow)


class ProductImage(Base):
    __tablename__ = "product_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    sort: Mapped[int] = mapped_column(Integer, default=0)


class ProductFile(Base):
    """A download that comes with a digital product or a course."""

    __tablename__ = "product_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    file_id: Mapped[str] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Lesson(Base):
    __tablename__ = "lessons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    title_uz: Mapped[str] = mapped_column(String(200))
    title_ru: Mapped[str | None] = mapped_column(String(200))
    body_uz: Mapped[str] = mapped_column(Text, default="")
    body_ru: Mapped[str | None] = mapped_column(Text)
    # A YouTube (unlisted), Vimeo or other embeddable video address.
    video_url: Mapped[str | None] = mapped_column(String(500))
    file_id: Mapped[str | None] = mapped_column(ForeignKey("files.id", ondelete="SET NULL"))
    # Free preview: open to everyone on the product page.
    is_preview: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Variant(Base):
    """A size or colour of a physical product, with its own stock."""

    __tablename__ = "variants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(80))
    stock: Mapped[int | None] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Buyer(Base):
    __tablename__ = "buyers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    # Raised on password change: every older session cookie stops working.
    session_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _ts()
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def external_id(self) -> str:
        """Our id for this buyer at the payment service."""
        return f"buyer-{self.id}"


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("buyers.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    items_uzs: Mapped[int] = mapped_column(BigInteger)
    delivery_uzs: Mapped[int] = mapped_column(BigInteger, default=0)
    total_uzs: Mapped[int] = mapped_column(BigInteger)
    checkout_session_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    checkout_url: Mapped[str | None] = mapped_column(String(500))
    payment_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # Delivery, for orders with physical products.
    needs_delivery: Mapped[bool] = mapped_column(Boolean, default=False)
    ship_name: Mapped[str | None] = mapped_column(String(120))
    ship_phone: Mapped[str | None] = mapped_column(String(20))
    ship_region: Mapped[str | None] = mapped_column(String(80))
    ship_address: Mapped[str | None] = mapped_column(String(500))
    ship_note: Mapped[str | None] = mapped_column(String(500))
    fulfillment: Mapped[str | None] = mapped_column(String(16))
    tracking: Mapped[str | None] = mapped_column(String(200))
    admin_note: Mapped[str | None] = mapped_column(Text)
    # Paid with the payment service's test keys (no real money). None: not known yet; the
    # payment service is asked again until it says. Test orders are left out of money totals.
    test: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _ts()
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _ts(onupdate=utcnow)


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    variant_id: Mapped[int | None] = mapped_column(ForeignKey("variants.id"))
    # What the buyer saw and paid: kept even if the product is renamed or repriced later.
    name: Mapped[str] = mapped_column(String(200))
    variant_name: Mapped[str | None] = mapped_column(String(80))
    unit_price_uzs: Mapped[int] = mapped_column(BigInteger)
    qty: Mapped[int] = mapped_column(Integer, default=1)


class Plan(Base):
    """A monthly subscription: the whole store or a chosen set of products."""

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    name_uz: Mapped[str] = mapped_column(String(200))
    name_ru: Mapped[str | None] = mapped_column(String(200))
    summary_uz: Mapped[str] = mapped_column(Text, default="")
    summary_ru: Mapped[str | None] = mapped_column(Text)
    description_uz: Mapped[str] = mapped_column(Text, default="")
    description_ru: Mapped[str | None] = mapped_column(Text)
    price_uzs: Mapped[int] = mapped_column(BigInteger)
    # Every digital product and course of the store, present and future.
    includes_all: Mapped[bool] = mapped_column(Boolean, default=False)
    # The recurring monthly price at the payment service (set by the admin panel).
    payment_price_id: Mapped[str | None] = mapped_column(String(64))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts(onupdate=utcnow)


class PlanProduct(Base):
    __tablename__ = "plan_products"

    plan_id: Mapped[int] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), primary_key=True
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("products.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Subscription(Base):
    """A buyer's subscription to a plan, mirrored from the payment service's events."""

    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("buyers.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), index=True)
    payment_subscription_id: Mapped[str] = mapped_column(String(64), unique=True)
    # incomplete, incomplete_expired, active, past_due, suspended, canceled (payment service's).
    status: Mapped[str] = mapped_column(String(24), default="incomplete")
    amount_uzs: Mapped[int | None] = mapped_column(BigInteger)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Paid with test keys, as the payment service reports it; None: not known yet.
    test: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts(onupdate=utcnow)


class WebhookEvent(Base):
    """Payment events already handled, so a redelivered event changes nothing twice."""

    __tablename__ = "webhook_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    type: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime] = _ts()


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = _ts(index=True)


__all__ = [
    "AuditLog",
    "Buyer",
    "Category",
    "FileChunk",
    "Lesson",
    "Order",
    "OrderItem",
    "Plan",
    "PlanProduct",
    "Product",
    "ProductFile",
    "ProductImage",
    "Setting",
    "StoredFile",
    "Subscription",
    "Variant",
    "WebhookEvent",
]
