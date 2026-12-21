"""Admin API for admin.promtchi.uz: /api/admin/*, Bearer ADMIN_API_KEY.

Products, categories, files, lessons, variants, plans, orders, buyers and settings. Nothing that
was sold is ever deleted: a product with orders is archived, a variant with orders is switched off.
"""

import hmac
import json
import re
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import auth, files, mxik
from .access import sub_open
from .models import (
    AuditLog,
    Buyer,
    Category,
    Lesson,
    Order,
    OrderItem,
    Plan,
    PlanProduct,
    Product,
    ProductFile,
    ProductImage,
    Setting,
    StoredFile,
    Subscription,
    Variant,
    utcnow,
)
from .orders import audit

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")
Kind = Literal["digital", "course", "physical"]
Status = Literal["draft", "live", "hidden", "archived"]
Fulfillment = Literal["new", "packing", "shipped", "delivered", "canceled"]
SETTINGS = (
    "delivery_fee_uzs",
    "delivery_note_uz",
    "delivery_note_ru",
    "delivery_mxik_code",
    "delivery_package_code",
)


# Money and counts leave out test payments (paid with the payment service's test keys).
REAL_ORDER = Order.test.is_not(True)


def real(sub: Subscription) -> bool:
    return sub.test is not True


def require_admin(request: Request) -> None:
    key = request.app.state.services.settings.admin_api_key.get_secret_value()
    given = request.headers.get("authorization", "")
    if not key or not hmac.compare_digest(given.encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "admin API key required")


def _iso(v) -> str | None:
    return v.isoformat() if v else None


def check_slug(slug: str) -> str:
    slug = slug.strip().lower()
    if not SLUG.match(slug):
        raise HTTPException(422, "slug: 3-80 characters, a-z, 0-9 and -")
    return slug


# Bodies


class CategoryIn(BaseModel):
    slug: str
    name_uz: str = Field(min_length=1, max_length=120)
    name_ru: str | None = Field(default=None, max_length=120)
    sort: int = 0
    active: bool = True


class CategoryPatch(BaseModel):
    name_uz: str | None = Field(default=None, min_length=1, max_length=120)
    name_ru: str | None = Field(default=None, max_length=120)
    sort: int | None = None
    active: bool | None = None


class ProductBase(BaseModel):
    category_id: int | None = None
    status: Status | None = None
    name_uz: str | None = Field(default=None, min_length=1, max_length=200)
    name_ru: str | None = Field(default=None, max_length=200)
    summary_uz: str | None = Field(default=None, max_length=1000)
    summary_ru: str | None = Field(default=None, max_length=1000)
    description_uz: str | None = Field(default=None, max_length=20000)
    description_ru: str | None = Field(default=None, max_length=20000)
    features_uz: str | None = Field(default=None, max_length=5000)
    features_ru: str | None = Field(default=None, max_length=5000)
    price_uzs: int | None = Field(default=None, ge=0, le=1_000_000_000)
    old_price_uzs: int | None = Field(default=None, ge=0, le=1_000_000_000)
    stock: int | None = Field(default=None, ge=0)
    cover_file_id: str | None = None
    sort: int | None = None
    # Tax classifier code (11 or 17 digits) and its package code; empty: the kind's code.
    mxik_code: str | None = Field(default=None, max_length=32)
    package_code: str | None = Field(default=None, max_length=32)


class ProductIn(ProductBase):
    slug: str
    kind: Kind
    name_uz: str = Field(min_length=1, max_length=200)
    price_uzs: int = Field(ge=0, le=1_000_000_000)


class ProductPatch(ProductBase):
    slug: str | None = None


class ImageIn(BaseModel):
    file_id: str
    sort: int = 0


class FileIn(BaseModel):
    file_id: str
    title: str = Field(min_length=1, max_length=200)
    sort: int = 0


class FilePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    sort: int | None = None


class LessonIn(BaseModel):
    title_uz: str = Field(min_length=1, max_length=200)
    title_ru: str | None = Field(default=None, max_length=200)
    body_uz: str = Field(default="", max_length=50000)
    body_ru: str | None = Field(default=None, max_length=50000)
    video_url: str | None = Field(default=None, max_length=500)
    file_id: str | None = None
    is_preview: bool = False
    sort: int = 0


class LessonPatch(BaseModel):
    title_uz: str | None = Field(default=None, min_length=1, max_length=200)
    title_ru: str | None = Field(default=None, max_length=200)
    body_uz: str | None = Field(default=None, max_length=50000)
    body_ru: str | None = Field(default=None, max_length=50000)
    video_url: str | None = Field(default=None, max_length=500)
    file_id: str | None = None
    is_preview: bool | None = None
    sort: int | None = None


class VariantIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    stock: int | None = Field(default=None, ge=0)
    sort: int = 0
    active: bool = True


class VariantPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    stock: int | None = Field(default=None, ge=0)
    sort: int | None = None
    active: bool | None = None


class UploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=127)
    size: int = Field(gt=0)
    sha256: str
    public: bool = False


class PlanBase(BaseModel):
    status: Status | None = None
    name_uz: str | None = Field(default=None, min_length=1, max_length=200)
    name_ru: str | None = Field(default=None, max_length=200)
    summary_uz: str | None = Field(default=None, max_length=1000)
    summary_ru: str | None = Field(default=None, max_length=1000)
    description_uz: str | None = Field(default=None, max_length=20000)
    description_ru: str | None = Field(default=None, max_length=20000)
    price_uzs: int | None = Field(default=None, ge=1000, le=1_000_000_000)
    includes_all: bool | None = None
    product_ids: list[int] | None = None
    payment_price_id: str | None = Field(default=None, max_length=64)
    sort: int | None = None


class PlanIn(PlanBase):
    slug: str
    name_uz: str = Field(min_length=1, max_length=200)
    price_uzs: int = Field(ge=1000, le=1_000_000_000)


class PlanPatch(PlanBase):
    slug: str | None = None


class OrderPatch(BaseModel):
    fulfillment: Fulfillment | None = None
    tracking: str | None = Field(default=None, max_length=200)
    admin_note: str | None = Field(default=None, max_length=4000)


class PasswordIn(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class SettingsIn(BaseModel):
    delivery_fee_uzs: int | None = Field(default=None, ge=0, le=100_000_000)
    delivery_note_uz: str | None = Field(default=None, max_length=1000)
    delivery_note_ru: str | None = Field(default=None, max_length=1000)
    delivery_mxik_code: str | None = Field(default=None, max_length=32)
    delivery_package_code: str | None = Field(default=None, max_length=32)


# Output


def category_out(c: Category) -> dict[str, Any]:
    return {
        "id": c.id,
        "slug": c.slug,
        "name_uz": c.name_uz,
        "name_ru": c.name_ru,
        "sort": c.sort,
        "active": c.active,
    }


PRODUCT_FIELDS = (
    "slug kind category_id status name_uz name_ru summary_uz summary_ru description_uz "
    "description_ru features_uz features_ru price_uzs old_price_uzs stock cover_file_id sort "
    "mxik_code package_code"
).split()


def product_out(p: Product) -> dict[str, Any]:
    out = {"id": p.id, **{f: getattr(p, f) for f in PRODUCT_FIELDS}}
    # The code its sales carry (its own or its kind's); None: it cannot be sold yet.
    receipt = mxik.for_product(p)
    out["receipt_mxik_code"] = receipt[0] if receipt else None
    out.update(created_at=_iso(p.created_at), updated_at=_iso(p.updated_at))
    return out


def file_out(f: StoredFile | None) -> dict[str, Any] | None:
    if f is None:
        return None
    return {
        "id": f.id,
        "filename": f.filename,
        "content_type": f.content_type,
        "size": f.size_bytes,
        "public": f.is_public,
        "status": f.status,
        "url": f"/media/{f.id}" if f.is_public else None,
    }


PLAN_FIELDS = (
    "slug status name_uz name_ru summary_uz summary_ru description_uz description_ru price_uzs "
    "includes_all payment_price_id sort"
).split()


def plan_out(p: Plan, product_ids: list[int], subscribers: int = 0) -> dict[str, Any]:
    return {
        "id": p.id,
        **{f: getattr(p, f) for f in PLAN_FIELDS},
        "product_ids": product_ids,
        "subscribers": subscribers,
        "created_at": _iso(p.created_at),
    }


def order_out(o: Order, buyer: Buyer | None, items: list[OrderItem]) -> dict[str, Any]:
    return {
        "id": o.id,
        "status": o.status,
        "buyer": buyer_ref(buyer),
        "items": [
            {
                "product_id": i.product_id,
                "variant_id": i.variant_id,
                "name": i.name,
                "variant_name": i.variant_name,
                "unit_price_uzs": i.unit_price_uzs,
                "qty": i.qty,
            }
            for i in items
        ],
        "items_uzs": o.items_uzs,
        "delivery_uzs": o.delivery_uzs,
        "total_uzs": o.total_uzs,
        "checkout_session_id": o.checkout_session_id,
        "payment_id": o.payment_id,
        "needs_delivery": o.needs_delivery,
        "ship": {
            "name": o.ship_name,
            "phone": o.ship_phone,
            "region": o.ship_region,
            "address": o.ship_address,
            "note": o.ship_note,
        }
        if o.needs_delivery
        else None,
        "fulfillment": o.fulfillment,
        "tracking": o.tracking,
        "admin_note": o.admin_note,
        "test": o.test,
        "created_at": _iso(o.created_at),
        "paid_at": _iso(o.paid_at),
    }


def buyer_ref(b: Buyer | None) -> dict[str, Any] | None:
    if b is None:
        return None
    return {"id": b.id, "name": b.name, "phone": b.phone, "email": b.email}


def sub_out(s: Subscription, buyer: Buyer | None, plan: Plan | None) -> dict[str, Any]:
    return {
        "id": s.id,
        "payment_subscription_id": s.payment_subscription_id,
        "status": s.status,
        "open": sub_open(s),
        "buyer": buyer_ref(buyer),
        "plan": {"id": plan.id, "slug": plan.slug, "name_uz": plan.name_uz} if plan else None,
        "amount_uzs": s.amount_uzs,
        "current_period_end": _iso(s.current_period_end),
        "canceled_at": _iso(s.canceled_at),
        "test": s.test,
        "created_at": _iso(s.created_at),
    }


def register(app: FastAPI) -> None:
    admin = [Depends(require_admin)]

    def svc(request: Request):
        return request.app.state.services

    Svc = Annotated[Any, Depends(svc)]

    async def get_or_404(session: AsyncSession, model, id_, what: str):
        row = await session.get(model, id_)
        if row is None:
            raise HTTPException(404, f"{what} not found")
        return row

    async def ready_file(session: AsyncSession, file_id: str | None, public: bool | None = None):
        if file_id is None:
            return None
        f = await session.get(StoredFile, file_id)
        if f is None or f.status != "ready":
            raise HTTPException(422, "file not found or not finished uploading")
        if public is True and not f.is_public:
            raise HTTPException(422, "images must be uploaded as public files")
        return f

    # Overview

    @app.get("/api/admin/overview", dependencies=admin)
    async def overview(s: Svc):
        async with s.maker() as session:
            now = utcnow()
            by_status = dict(
                (
                    await session.execute(
                        select(Product.status, func.count()).group_by(Product.status)
                    )
                ).all()
            )
            paid = (Order.status == "paid") & REAL_ORDER
            revenue_all = await session.scalar(
                select(func.coalesce(func.sum(Order.total_uzs), 0)).where(paid)
            )
            revenue_30 = await session.scalar(
                select(func.coalesce(func.sum(Order.total_uzs), 0)).where(
                    paid, Order.paid_at >= now - timedelta(days=30)
                )
            )
            orders_30 = await session.scalar(
                select(func.count()).where(paid, Order.paid_at >= now - timedelta(days=30))
            )
            to_ship = await session.scalar(
                select(func.count()).where(paid, Order.fulfillment.in_(("new", "packing")))
            )
            all_subs = (await session.scalars(select(Subscription))).all()
            subs = [x for x in all_subs if real(x)]
            test_paid = (Order.status == "paid") & Order.test.is_(True)
            open_subs = [x for x in subs if sub_open(x)]
            renewing = [x for x in subs if x.status in ("active", "past_due")]
            return {
                "products": by_status,
                "revenue_uzs": revenue_all,
                "revenue_30d_uzs": revenue_30,
                "orders_30d": orders_30,
                "to_ship": to_ship,
                "buyers": await session.scalar(select(func.count()).select_from(Buyer)),
                "subscriptions_open": len(open_subs),
                "monthly_recurring_uzs": sum(x.amount_uzs or 0 for x in renewing),
                "past_due": sum(1 for x in subs if x.status == "past_due"),
                # Test payments, shown apart and never added to the money above.
                "test": {
                    "orders": await session.scalar(select(func.count()).where(test_paid)),
                    "orders_uzs": await session.scalar(
                        select(func.coalesce(func.sum(Order.total_uzs), 0)).where(test_paid)
                    ),
                    "subscriptions_open": sum(1 for x in all_subs if not real(x) and sub_open(x)),
                },
            }

    # Categories

    @app.get("/api/admin/categories", dependencies=admin)
    async def list_categories(s: Svc):
        async with s.maker() as session:
            rows = (
                await session.scalars(select(Category).order_by(Category.sort, Category.id))
            ).all()
            return [category_out(c) for c in rows]

    @app.post("/api/admin/categories", dependencies=admin, status_code=201)
    async def create_category(s: Svc, body: CategoryIn):
        slug = check_slug(body.slug)
        async with s.maker() as session:
            if await session.scalar(select(Category.id).where(Category.slug == slug)):
                raise HTTPException(409, "a category with this slug exists")
            c = Category(**{**body.model_dump(), "slug": slug})
            session.add(c)
            await session.flush()
            audit(session, "category.created", slug)
            await session.commit()
            return category_out(c)

    @app.patch("/api/admin/categories/{cat_id}", dependencies=admin)
    async def patch_category(s: Svc, cat_id: int, body: CategoryPatch):
        async with s.maker() as session:
            c = await get_or_404(session, Category, cat_id, "category")
            for k, v in body.model_dump(exclude_unset=True).items():
                if k in ("name_uz", "sort", "active") and v is None:
                    continue
                setattr(c, k, v)
            audit(session, "category.changed", c.slug)
            await session.commit()
            return category_out(c)

    # Uploads

    @app.post("/api/admin/uploads", dependencies=admin, status_code=201)
    async def start_upload(s: Svc, body: UploadIn):
        st = s.settings
        async with s.maker() as session:
            try:
                f = await files.start(
                    session,
                    body.filename,
                    body.content_type,
                    body.size,
                    body.sha256,
                    body.public,
                    st.chunk_bytes,
                    st.max_file_mb * 1024 * 1024,
                )
            except files.FileError as exc:
                raise HTTPException(422, str(exc)) from None
            await session.commit()
            return {**file_out(f), "chunk_bytes": st.chunk_bytes, "chunk_count": f.chunk_count}

    @app.put("/api/admin/uploads/{file_id}/chunks/{seq}", dependencies=admin)
    async def put_chunk(s: Svc, request: Request, file_id: str, seq: int):
        limit = s.settings.chunk_bytes
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > limit:
                raise HTTPException(413, f"a chunk is at most {limit} bytes")
        async with s.maker() as session:
            f = await get_or_404(session, StoredFile, file_id, "upload")
            try:
                await files.put_chunk(session, f, seq, bytes(data), limit)
            except files.FileError as exc:
                raise HTTPException(422, str(exc)) from None
            await session.commit()
            return {"ok": True, "seq": seq}

    @app.post("/api/admin/uploads/{file_id}/finish", dependencies=admin)
    async def finish_upload(s: Svc, file_id: str):
        async with s.maker() as session:
            f = await get_or_404(session, StoredFile, file_id, "upload")
            try:
                await files.finish(session, f)
            except files.FileError as exc:
                raise HTTPException(422, str(exc)) from None
            audit(session, "file.uploaded", f.id, filename=f.filename, size=f.size_bytes)
            await session.commit()
            return file_out(f)

    # Products

    async def product_detail(session: AsyncSession, p: Product) -> dict[str, Any]:
        out = product_out(p)
        images = (
            await session.scalars(
                select(ProductImage)
                .where(ProductImage.product_id == p.id)
                .order_by(ProductImage.sort, ProductImage.id)
            )
        ).all()
        pfiles = (
            await session.scalars(
                select(ProductFile)
                .where(ProductFile.product_id == p.id)
                .order_by(ProductFile.sort, ProductFile.id)
            )
        ).all()
        lessons = (
            await session.scalars(
                select(Lesson).where(Lesson.product_id == p.id).order_by(Lesson.sort, Lesson.id)
            )
        ).all()
        variants = (
            await session.scalars(
                select(Variant).where(Variant.product_id == p.id).order_by(Variant.sort, Variant.id)
            )
        ).all()
        ids = (
            {i.file_id for i in images}
            | {f.file_id for f in pfiles}
            | {x.file_id for x in lessons if x.file_id}
        )
        if p.cover_file_id:
            ids.add(p.cover_file_id)
        stored = {
            f.id: f
            for f in (await session.scalars(select(StoredFile).where(StoredFile.id.in_(ids)))).all()
        }
        out["cover"] = file_out(stored.get(p.cover_file_id)) if p.cover_file_id else None
        out["images"] = [
            {"id": i.id, "sort": i.sort, "file": file_out(stored.get(i.file_id))} for i in images
        ]
        out["files"] = [
            {"id": f.id, "title": f.title, "sort": f.sort, "file": file_out(stored.get(f.file_id))}
            for f in pfiles
        ]
        out["lessons"] = [
            {
                "id": x.id,
                "title_uz": x.title_uz,
                "title_ru": x.title_ru,
                "body_uz": x.body_uz,
                "body_ru": x.body_ru,
                "video_url": x.video_url,
                "file": file_out(stored.get(x.file_id)) if x.file_id else None,
                "is_preview": x.is_preview,
                "sort": x.sort,
            }
            for x in lessons
        ]
        out["variants"] = [
            {"id": v.id, "name": v.name, "stock": v.stock, "sort": v.sort, "active": v.active}
            for v in variants
        ]
        out["plan_ids"] = list(
            (
                await session.scalars(
                    select(PlanProduct.plan_id).where(PlanProduct.product_id == p.id)
                )
            ).all()
        )
        out["sold"] = await session.scalar(
            select(func.coalesce(func.sum(OrderItem.qty), 0))
            .join(Order, Order.id == OrderItem.order_id)
            .where(OrderItem.product_id == p.id, Order.status == "paid", REAL_ORDER)
        )
        return out

    async def apply_product(session: AsyncSession, p: Product, data: dict[str, Any]) -> None:
        going_live = data.get("status") == "live"
        if "slug" in data and data["slug"] is not None:
            slug = check_slug(data["slug"])
            other = await session.scalar(select(Product.id).where(Product.slug == slug))
            if other is not None and other != p.id:
                raise HTTPException(409, "a product with this slug exists")
            p.slug = slug
        if data.get("category_id") is not None:
            await get_or_404(session, Category, data["category_id"], "category")
        if data.get("cover_file_id"):
            await ready_file(session, data["cover_file_id"], public=True)
        if "mxik_code" in data or "package_code" in data:
            code = data.pop("mxik_code", p.mxik_code)
            package = data.pop("package_code", None)
            try:
                p.mxik_code, p.package_code = mxik.checked(code, package)
            except mxik.MxikError as exc:
                raise HTTPException(422, str(exc)) from None
        for k, v in data.items():
            if k == "slug":
                continue
            if k in ("name_uz", "status", "price_uzs", "sort") and v is None:
                continue
            if k in ("summary_uz", "description_uz", "features_uz") and v is None:
                v = ""
            if isinstance(v, str) and k.endswith("_ru"):
                v = v.strip() or None
            setattr(p, k, v)
        if p.kind != "physical":
            p.stock = None
        if going_live and p.price_uzs > 0 and mxik.for_product(p) is None:
            raise HTTPException(
                422,
                "Bu mahsulotni sotuvga çiqarib bölmaydi: unga MXIK (soliq) kodi kerak "
                "(tasnif.soliq.uz dan kod va qadoq kodi).",
            )

    @app.get("/api/admin/products", dependencies=admin)
    async def list_products(s: Svc, status: str = "", kind: str = "", q: str = ""):
        async with s.maker() as session:
            query = select(Product).order_by(Product.sort, Product.created_at.desc())
            if status:
                query = query.where(Product.status == status)
            if kind:
                query = query.where(Product.kind == kind)
            if q:
                like = f"%{q.strip().lower()}%"
                query = query.where(
                    func.lower(Product.name_uz).like(like) | func.lower(Product.slug).like(like)
                )
            rows = (await session.scalars(query)).all()
            sold = dict(
                (
                    await session.execute(
                        select(OrderItem.product_id, func.sum(OrderItem.qty))
                        .join(Order, Order.id == OrderItem.order_id)
                        .where(Order.status == "paid", REAL_ORDER)
                        .group_by(OrderItem.product_id)
                    )
                ).all()
            )
            return [{**product_out(p), "sold": sold.get(p.id, 0)} for p in rows]

    @app.post("/api/admin/products", dependencies=admin, status_code=201)
    async def create_product(s: Svc, body: ProductIn):
        async with s.maker() as session:
            data = body.model_dump()
            p = Product(kind=body.kind, slug="", name_uz=body.name_uz, price_uzs=body.price_uzs)
            session.add(p)
            data.pop("kind")
            await apply_product(session, p, data)
            if p.status is None:
                p.status = "draft"
            await session.flush()
            audit(session, "product.created", p.slug, kind=p.kind)
            await session.commit()
            return await product_detail(session, p)

    @app.get("/api/admin/products/{product_id}", dependencies=admin)
    async def get_product(s: Svc, product_id: int):
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            return await product_detail(session, p)

    @app.patch("/api/admin/products/{product_id}", dependencies=admin)
    async def patch_product(s: Svc, product_id: int, body: ProductPatch):
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            changes = body.model_dump(exclude_unset=True)
            await apply_product(session, p, changes)
            audit(session, "product.changed", p.slug, fields=sorted(changes))
            await session.commit()
            return await product_detail(session, p)

    @app.delete("/api/admin/products/{product_id}", dependencies=admin)
    async def delete_product(s: Svc, product_id: int):
        """Removed only if nobody ever ordered it; otherwise archived (buyers keep access)."""
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            ordered = await session.scalar(select(func.count()).where(OrderItem.product_id == p.id))
            if ordered:
                p.status = "archived"
                audit(session, "product.archived", p.slug)
                await session.commit()
                return {"archived": True, "deleted": False}
            audit(session, "product.deleted", p.slug)
            await session.delete(p)
            await session.commit()
            return {"archived": False, "deleted": True}

    @app.post("/api/admin/products/{product_id}/images", dependencies=admin, status_code=201)
    async def add_image(s: Svc, product_id: int, body: ImageIn):
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            await ready_file(session, body.file_id, public=True)
            session.add(ProductImage(product_id=p.id, file_id=body.file_id, sort=body.sort))
            if not p.cover_file_id:
                p.cover_file_id = body.file_id
            await session.commit()
            return await product_detail(session, p)

    @app.delete("/api/admin/images/{image_id}", dependencies=admin)
    async def delete_image(s: Svc, image_id: int):
        async with s.maker() as session:
            img = await get_or_404(session, ProductImage, image_id, "image")
            p = await session.get(Product, img.product_id)
            if p and p.cover_file_id == img.file_id:
                p.cover_file_id = None
            await session.delete(img)
            await session.commit()
            return await product_detail(session, p)

    @app.post("/api/admin/products/{product_id}/files", dependencies=admin, status_code=201)
    async def add_file(s: Svc, product_id: int, body: FileIn):
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            if p.kind == "physical":
                raise HTTPException(422, "physical products have no downloads")
            await ready_file(session, body.file_id)
            session.add(
                ProductFile(product_id=p.id, file_id=body.file_id, title=body.title, sort=body.sort)
            )
            audit(session, "product.file_added", p.slug, title=body.title)
            await session.commit()
            return await product_detail(session, p)

    @app.patch("/api/admin/product-files/{pf_id}", dependencies=admin)
    async def patch_file(s: Svc, pf_id: int, body: FilePatch):
        async with s.maker() as session:
            pf = await get_or_404(session, ProductFile, pf_id, "file")
            for k, v in body.model_dump(exclude_unset=True).items():
                if v is not None:
                    setattr(pf, k, v)
            await session.commit()
            return await product_detail(session, await session.get(Product, pf.product_id))

    @app.delete("/api/admin/product-files/{pf_id}", dependencies=admin)
    async def delete_file(s: Svc, pf_id: int):
        async with s.maker() as session:
            pf = await get_or_404(session, ProductFile, pf_id, "file")
            p = await session.get(Product, pf.product_id)
            audit(session, "product.file_removed", p.slug if p else None, title=pf.title)
            await session.delete(pf)
            await session.commit()
            return await product_detail(session, p)

    @app.post("/api/admin/products/{product_id}/lessons", dependencies=admin, status_code=201)
    async def add_lesson(s: Svc, product_id: int, body: LessonIn):
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            if p.kind != "course":
                raise HTTPException(422, "only courses have lessons")
            await ready_file(session, body.file_id)
            data = body.model_dump()
            data["title_ru"] = (data["title_ru"] or "").strip() or None
            data["body_ru"] = (data["body_ru"] or "").strip() or None
            data["video_url"] = (data["video_url"] or "").strip() or None
            session.add(Lesson(product_id=p.id, **data))
            await session.commit()
            return await product_detail(session, p)

    @app.patch("/api/admin/lessons/{lesson_id}", dependencies=admin)
    async def patch_lesson(s: Svc, lesson_id: int, body: LessonPatch):
        async with s.maker() as session:
            x = await get_or_404(session, Lesson, lesson_id, "lesson")
            changes = body.model_dump(exclude_unset=True)
            if changes.get("file_id"):
                await ready_file(session, changes["file_id"])
            for k, v in changes.items():
                if k in ("title_uz", "is_preview", "sort", "body_uz") and v is None:
                    continue
                if isinstance(v, str) and k in ("title_ru", "body_ru", "video_url", "file_id"):
                    v = v.strip() or None
                setattr(x, k, v)
            await session.commit()
            return await product_detail(session, await session.get(Product, x.product_id))

    @app.delete("/api/admin/lessons/{lesson_id}", dependencies=admin)
    async def delete_lesson(s: Svc, lesson_id: int):
        async with s.maker() as session:
            x = await get_or_404(session, Lesson, lesson_id, "lesson")
            p = await session.get(Product, x.product_id)
            await session.delete(x)
            await session.commit()
            return await product_detail(session, p)

    @app.post("/api/admin/products/{product_id}/variants", dependencies=admin, status_code=201)
    async def add_variant(s: Svc, product_id: int, body: VariantIn):
        async with s.maker() as session:
            p = await get_or_404(session, Product, product_id, "product")
            if p.kind != "physical":
                raise HTTPException(422, "only physical products have variants")
            session.add(Variant(product_id=p.id, **body.model_dump()))
            await session.commit()
            return await product_detail(session, p)

    @app.patch("/api/admin/variants/{variant_id}", dependencies=admin)
    async def patch_variant(s: Svc, variant_id: int, body: VariantPatch):
        async with s.maker() as session:
            v = await get_or_404(session, Variant, variant_id, "variant")
            for k, val in body.model_dump(exclude_unset=True).items():
                if k in ("name", "sort", "active") and val is None:
                    continue
                setattr(v, k, val)
            await session.commit()
            return await product_detail(session, await session.get(Product, v.product_id))

    @app.delete("/api/admin/variants/{variant_id}", dependencies=admin)
    async def delete_variant(s: Svc, variant_id: int):
        async with s.maker() as session:
            v = await get_or_404(session, Variant, variant_id, "variant")
            p = await session.get(Product, v.product_id)
            if await session.scalar(select(func.count()).where(OrderItem.variant_id == v.id)):
                v.active = False
            else:
                await session.delete(v)
            await session.commit()
            return await product_detail(session, p)

    # Plans

    async def plan_detail(session: AsyncSession, p: Plan) -> dict[str, Any]:
        ids = list(
            (
                await session.scalars(
                    select(PlanProduct.product_id).where(PlanProduct.plan_id == p.id)
                )
            ).all()
        )
        subs = (
            await session.scalars(select(Subscription).where(Subscription.plan_id == p.id))
        ).all()
        return plan_out(p, ids, sum(1 for x in subs if sub_open(x) and real(x)))

    async def apply_plan(session: AsyncSession, p: Plan, data: dict[str, Any]) -> None:
        if data.get("slug") is not None:
            slug = check_slug(data["slug"])
            other = await session.scalar(select(Plan.id).where(Plan.slug == slug))
            if other is not None and other != p.id:
                raise HTTPException(409, "a plan with this slug exists")
            p.slug = slug
        ids = data.pop("product_ids", None)
        for k, v in data.items():
            if k == "slug":
                continue
            if k in ("name_uz", "status", "price_uzs", "includes_all", "sort") and v is None:
                continue
            if k in ("summary_uz", "description_uz") and v is None:
                v = ""
            if isinstance(v, str) and (k.endswith("_ru") or k == "payment_price_id"):
                v = v.strip() or None
            setattr(p, k, v)
        if ids is not None:
            ids = sorted(set(ids))
            found = (await session.scalars(select(Product).where(Product.id.in_(ids)))).all()
            if len(found) != len(ids):
                raise HTTPException(422, "unknown product in product_ids")
            if any(x.kind == "physical" for x in found):
                raise HTTPException(422, "merch (physical products) cannot be in a plan")
            await session.flush()
            for row in (
                await session.scalars(select(PlanProduct).where(PlanProduct.plan_id == p.id))
            ).all():
                await session.delete(row)
            await session.flush()
            for pid in ids:
                session.add(PlanProduct(plan_id=p.id, product_id=pid))
        if p.status == "live" and not p.payment_price_id:
            raise HTTPException(422, "a live plan needs its monthly price at the payment service")

    @app.get("/api/admin/plans", dependencies=admin)
    async def list_plans(s: Svc):
        async with s.maker() as session:
            rows = (await session.scalars(select(Plan).order_by(Plan.sort, Plan.id))).all()
            return [await plan_detail(session, p) for p in rows]

    @app.post("/api/admin/plans", dependencies=admin, status_code=201)
    async def create_plan(s: Svc, body: PlanIn):
        async with s.maker() as session:
            p = Plan(slug="", name_uz=body.name_uz, price_uzs=body.price_uzs, status="draft")
            session.add(p)
            await session.flush()
            await apply_plan(session, p, body.model_dump())
            await session.flush()
            audit(session, "plan.created", p.slug, price_uzs=p.price_uzs)
            await session.commit()
            return await plan_detail(session, p)

    @app.get("/api/admin/plans/{plan_id}", dependencies=admin)
    async def get_plan(s: Svc, plan_id: int):
        async with s.maker() as session:
            return await plan_detail(session, await get_or_404(session, Plan, plan_id, "plan"))

    @app.patch("/api/admin/plans/{plan_id}", dependencies=admin)
    async def patch_plan(s: Svc, plan_id: int, body: PlanPatch):
        async with s.maker() as session:
            p = await get_or_404(session, Plan, plan_id, "plan")
            changes = body.model_dump(exclude_unset=True)
            await apply_plan(session, p, dict(changes))
            audit(session, "plan.changed", p.slug, fields=sorted(changes))
            await session.commit()
            return await plan_detail(session, p)

    # Orders

    @app.get("/api/admin/orders", dependencies=admin)
    async def list_orders(
        s: Svc, status: str = "", fulfillment: str = "", q: str = "", limit: int = 200
    ):
        async with s.maker() as session:
            query = select(Order).order_by(Order.id.desc()).limit(max(1, min(limit, 500)))
            if status:
                query = query.where(Order.status == status)
            if fulfillment:
                query = query.where(Order.fulfillment == fulfillment)
            if q:
                text = q.strip()
                digits = "".join(c for c in text if c.isdigit())
                cond = Buyer.name.ilike(f"%{text}%")
                if digits:
                    cond = cond | Buyer.phone.like(f"%{digits}%")
                    if text.lstrip("#").isdigit():
                        cond = cond | (Order.id == int(text.lstrip("#")))
                query = query.join(Buyer, Buyer.id == Order.buyer_id).where(cond)
            rows = (await session.scalars(query)).all()
            buyers = {
                b.id: b
                for b in (
                    await session.scalars(
                        select(Buyer).where(Buyer.id.in_({o.buyer_id for o in rows}))
                    )
                ).all()
            }
            items: dict[int, list[OrderItem]] = {}
            for i in (
                await session.scalars(
                    select(OrderItem).where(OrderItem.order_id.in_([o.id for o in rows]))
                )
            ).all():
                items.setdefault(i.order_id, []).append(i)
            return [order_out(o, buyers.get(o.buyer_id), items.get(o.id, [])) for o in rows]

    async def order_detail(session: AsyncSession, o: Order) -> dict[str, Any]:
        items = (await session.scalars(select(OrderItem).where(OrderItem.order_id == o.id))).all()
        return order_out(o, await session.get(Buyer, o.buyer_id), list(items))

    @app.get("/api/admin/orders/{order_id}", dependencies=admin)
    async def get_order(s: Svc, order_id: int):
        async with s.maker() as session:
            return await order_detail(session, await get_or_404(session, Order, order_id, "order"))

    @app.patch("/api/admin/orders/{order_id}", dependencies=admin)
    async def patch_order(s: Svc, order_id: int, body: OrderPatch):
        async with s.maker() as session:
            o = await get_or_404(session, Order, order_id, "order")
            changes = body.model_dump(exclude_unset=True)
            if "fulfillment" in changes and not o.needs_delivery:
                raise HTTPException(422, "this order has nothing to deliver")
            for k, v in changes.items():
                if isinstance(v, str):
                    v = v.strip() or None
                if k == "fulfillment" and v is None:
                    continue
                setattr(o, k, v)
            audit(
                session, "order.changed", f"order-{o.id}", **{k: str(v) for k, v in changes.items()}
            )
            await session.commit()
            return await order_detail(session, o)

    # Buyers and subscriptions

    @app.get("/api/admin/buyers", dependencies=admin)
    async def list_buyers(s: Svc, q: str = ""):
        async with s.maker() as session:
            query = select(Buyer).order_by(Buyer.id.desc()).limit(500)
            if q:
                text = q.strip()
                digits = "".join(c for c in text if c.isdigit())
                cond = Buyer.name.ilike(f"%{text}%")
                if digits:
                    cond = cond | Buyer.phone.like(f"%{digits}%")
                query = query.where(cond)
            rows = (await session.scalars(query)).all()
            spent = dict(
                (
                    await session.execute(
                        select(Order.buyer_id, func.sum(Order.total_uzs))
                        .where(Order.status == "paid", REAL_ORDER)
                        .group_by(Order.buyer_id)
                    )
                ).all()
            )
            return [
                {**buyer_ref(b), "created_at": _iso(b.created_at), "spent_uzs": spent.get(b.id, 0)}
                for b in rows
            ]

    @app.get("/api/admin/buyers/{buyer_id}", dependencies=admin)
    async def get_buyer(s: Svc, buyer_id: int):
        async with s.maker() as session:
            b = await get_or_404(session, Buyer, buyer_id, "buyer")
            orders = (
                await session.scalars(
                    select(Order).where(Order.buyer_id == b.id).order_by(Order.id.desc())
                )
            ).all()
            subs = (
                await session.scalars(select(Subscription).where(Subscription.buyer_id == b.id))
            ).all()
            plans = {p.id: p for p in (await session.scalars(select(Plan))).all()}
            return {
                **buyer_ref(b),
                "created_at": _iso(b.created_at),
                "last_login_at": _iso(b.last_login_at),
                "orders": [await order_detail(session, o) for o in orders],
                "subscriptions": [sub_out(x, b, plans.get(x.plan_id)) for x in subs],
            }

    @app.post("/api/admin/buyers/{buyer_id}/password", dependencies=admin)
    async def set_password(s: Svc, buyer_id: int, body: PasswordIn):
        async with s.maker() as session:
            b = await get_or_404(session, Buyer, buyer_id, "buyer")
            b.password_hash = auth.hash_password(body.password)
            b.session_version += 1
            audit(session, "buyer.password_set_by_admin", f"buyer-{b.id}")
            await session.commit()
            return {"ok": True}

    @app.get("/api/admin/subscriptions", dependencies=admin)
    async def list_subs(s: Svc):
        async with s.maker() as session:
            subs = (
                await session.scalars(select(Subscription).order_by(Subscription.id.desc()))
            ).all()
            buyers = {
                b.id: b
                for b in (
                    await session.scalars(
                        select(Buyer).where(Buyer.id.in_({x.buyer_id for x in subs}))
                    )
                ).all()
            }
            plans = {p.id: p for p in (await session.scalars(select(Plan))).all()}
            return [sub_out(x, buyers.get(x.buyer_id), plans.get(x.plan_id)) for x in subs]

    # Settings and history

    @app.get("/api/admin/settings", dependencies=admin)
    async def get_settings_(s: Svc):
        async with s.maker() as session:
            rows = {r.key: r.value for r in (await session.scalars(select(Setting))).all()}
            fee = rows.get("delivery_fee_uzs", "0")
            return {
                "delivery_fee_uzs": int(fee) if fee.isdigit() else 0,
                "delivery_note_uz": rows.get("delivery_note_uz", ""),
                "delivery_note_ru": rows.get("delivery_note_ru", ""),
                "delivery_mxik_code": rows.get("delivery_mxik_code", ""),
                "delivery_package_code": rows.get("delivery_package_code", ""),
            }

    @app.put("/api/admin/settings", dependencies=admin)
    async def put_settings(s: Svc, body: SettingsIn):
        values = body.model_dump(exclude_unset=True)
        if values.get("delivery_mxik_code") is not None:
            try:
                code, package = mxik.checked(
                    values["delivery_mxik_code"], values.get("delivery_package_code")
                )
            except mxik.MxikError as exc:
                raise HTTPException(422, str(exc)) from None
            values["delivery_mxik_code"], values["delivery_package_code"] = (
                code or "",
                package or "",
            )
        async with s.maker() as session:
            for k, v in values.items():
                if k not in SETTINGS or v is None:
                    continue
                row = await session.get(Setting, k)
                value = str(v).strip()
                if row is None:
                    session.add(Setting(key=k, value=value))
                else:
                    row.value = value
            audit(
                session,
                "settings.changed",
                None,
                **{k: str(v) for k, v in body.model_dump(exclude_unset=True).items()},
            )
            await session.commit()
        return await get_settings_(s)

    @app.get("/api/admin/audit", dependencies=admin)
    async def audit_log(s: Svc, limit: int = 200):
        async with s.maker() as session:
            rows = (
                await session.scalars(
                    select(AuditLog).order_by(AuditLog.id.desc()).limit(max(1, min(limit, 1000)))
                )
            ).all()
            return [
                {
                    "id": r.id,
                    "action": r.action,
                    "target": r.target,
                    "details": json.loads(r.details or "{}"),
                    "created_at": _iso(r.created_at),
                }
                for r in rows
            ]
