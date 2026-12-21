"""The storefront: catalog, product and plan pages, cart, checkout, buyer accounts, library.

Uzbek pages live at /, Russian ones at /ru/. Every page route is registered under both.
"""

import hashlib
import hmac
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import auth, files, legal, mxik
from .access import Access, access_for, as_utc, plans_with_product, sub_open
from .i18n import LANGS, t
from .models import (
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
from .orders import apply_checkout, apply_subscription, audit, mark_paid
from .payments import PaymentError

HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
_ASSETS: dict[str, str] = {}


def asset(path: str) -> str:
    """/static/... with ?v=<content hash>, so a deploy never serves a stale cached file."""
    if path not in _ASSETS:
        f = HERE / path.lstrip("/")
        digest = hashlib.sha256(f.read_bytes()).hexdigest()[:10] if f.is_file() else "0"
        _ASSETS[path] = f"{path}?v={digest}"
    return _ASSETS[path]


LISTED = ("live",)
OPEN_PAGE = ("live", "hidden")
MAX_CART_LINES = 30
MAX_QTY = 20
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# Helpers used by templates


def price(value: int | None) -> str:
    return f"{int(value or 0):,}".replace(",", " ")


def paras(text: str | None) -> Markup:
    """Plain text -> paragraphs (blank line) with line breaks kept; everything escaped."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", (text or "").replace("\r", "")) if b.strip()]
    return Markup("".join(f"<p>{escape(b)}</p>".replace("\n", "<br>") for b in blocks))


def lines(text: str | None) -> list[str]:
    return [x.strip(" -•\t") for x in (text or "").splitlines() if x.strip(" -•\t")]


def loc(obj: Any, field: str, lang: str) -> str:
    """The `field` text in `lang`, falling back to Uzbek."""
    value = getattr(obj, f"{field}_{lang}", None) if lang != "uz" else None
    return value or getattr(obj, f"{field}_uz", "") or ""


def monogram(name: str) -> str:
    words = [w for w in re.split(r"[\s\-:]+", name) if w]
    if not words:
        return "P"
    if len(words) == 1:
        return words[0][:2].capitalize()
    return (words[0][0] + words[1][0]).upper()


YOUTUBE = re.compile(
    r"^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|embed/|shorts/|live/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{6,20})"
)
VIMEO = re.compile(r"^https?://(?:www\.)?vimeo\.com/(\d+)(?:/([0-9a-f]+))?")


def embed_url(url: str | None) -> str | None:
    """A player address for an iframe: YouTube (no-cookie), Vimeo, or any other https link."""
    if not url:
        return None
    url = url.strip()
    m = YOUTUBE.match(url)
    if m:
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}"
    m = VIMEO.match(url)
    if m:
        h = f"?h={m.group(2)}" if m.group(2) else ""
        return f"https://player.vimeo.com/video/{m.group(1)}{h}"
    return url if url.startswith("https://") else None


def media_url(file_id: str | None) -> str | None:
    return f"/media/{file_id}" if file_id else None


# Request context


@dataclass
class Ctx:
    lang: str
    prefix: str
    buyer: Buyer | None
    csrf: str
    set_csrf: bool
    cart: list[dict[str, int]]

    def url(self, path: str = "/") -> str:
        if not self.prefix:
            return path
        return self.prefix + (path if path != "/" else "/")


def services(request: Request):
    return request.app.state.services


def lang_of(request: Request) -> str:
    path = request.url.path
    return "ru" if path == "/ru" or path.startswith("/ru/") else "uz"


def secret_of(request: Request) -> str:
    return services(request).settings.session_secret.get_secret_value()


def read_cart(request: Request) -> list[dict[str, int]]:
    secret = secret_of(request)
    data = auth.unsign(secret, "cart", request.cookies.get(auth.CART_COOKIE)) if secret else None
    out: list[dict[str, int]] = []
    if isinstance(data, list):
        for line in data[:MAX_CART_LINES]:
            if not isinstance(line, dict):
                continue
            p, v, q = line.get("p"), line.get("v"), line.get("q")
            if isinstance(p, int) and (v is None or isinstance(v, int)) and isinstance(q, int):
                out.append({"p": p, "v": v, "q": max(1, min(MAX_QTY, q))})
    return out


async def context(request: Request, session: AsyncSession) -> Ctx:
    lang = lang_of(request)
    secret = secret_of(request)
    buyer = None
    if secret:
        found = auth.read_session(secret, request.cookies.get(auth.SESSION_COOKIE))
        if found:
            b = await session.get(Buyer, found[0])
            if b is not None and b.session_version == found[1]:
                buyer = b
    csrf = request.cookies.get(auth.CSRF_COOKIE) or ""
    fresh = len(csrf) < 20
    if fresh:
        csrf = auth.new_csrf()
    return Ctx(lang, "/ru" if lang == "ru" else "", buyer, csrf, fresh, read_cart(request))


def alternates(request: Request) -> dict[str, str]:
    path = request.url.path
    base = path[3:] if path == "/ru" or path.startswith("/ru/") else path
    base = base or "/"
    return {"uz": base, "ru": "/ru" + base}


def render(
    request: Request, ctx: Ctx, name: str, status_code: int = 200, **kw: Any
) -> HTMLResponse:
    s = services(request).settings
    tz = ZoneInfo(s.timezone)

    def date(value: datetime | None) -> str:
        v = as_utc(value)
        return v.astimezone(tz).strftime("%d.%m.%Y") if v else ""

    def datetime_(value: datetime | None) -> str:
        v = as_utc(value)
        return v.astimezone(tz).strftime("%d.%m.%Y %H:%M") if v else ""

    response = templates.TemplateResponse(
        request,
        name,
        {
            "lang": ctx.lang,
            "langs": LANGS,
            "ctx": ctx,
            "buyer": ctx.buyer,
            "csrf": ctx.csrf,
            "cart_count": sum(line["q"] for line in ctx.cart),
            "cfg": s,
            "alternates": alternates(request),
            "path": request.url.path,
            "year": utcnow().year,
            "url": ctx.url,
            "asset": asset,
            "t": lambda key, **a: t(ctx.lang, key, **a),
            "loc": lambda obj, field: loc(obj, field, ctx.lang),
            "price": price,
            "paras": paras,
            "lines": lines,
            "monogram": monogram,
            "media": media_url,
            "embed": embed_url,
            "date": date,
            "datetime": datetime_,
            "page": name.split("/")[-1].split(".")[0],
            **kw,
        },
        status_code=status_code,
    )
    if ctx.set_csrf:
        response.set_cookie(
            auth.CSRF_COOKIE,
            ctx.csrf,
            max_age=86400 * 30,
            httponly=True,
            samesite="lax",
            secure=s.secure_cookies,
        )
    return response


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


async def form_of(request: Request) -> dict[str, str]:
    """The posted form, refused unless it carries our CSRF token and comes from this site."""
    form = await request.form()
    token = str(form.get("csrf", ""))
    cookie = request.cookies.get(auth.CSRF_COOKIE, "")
    if not cookie or not hmac.compare_digest(token, cookie):
        raise HTTPException(403, "form expired")
    origin = request.headers.get("origin")
    if origin and origin != "null":
        host = request.headers.get("host", "")
        if urlsplit(origin).netloc != host:
            raise HTTPException(403, "cross-site request")
    return {k: str(v) for k, v in form.items() if isinstance(v, str)}


def set_cart(response: Response, request: Request, cart: list[dict[str, int]]) -> None:
    s = services(request).settings
    if not cart:
        response.delete_cookie(auth.CART_COOKIE)
        return
    response.set_cookie(
        auth.CART_COOKIE,
        auth.sign(secret_of(request), "cart", cart[:MAX_CART_LINES]),
        max_age=86400 * 30,
        httponly=True,
        samesite="lax",
        secure=s.secure_cookies,
    )


def login_cookie(response: Response, request: Request, buyer: Buyer) -> None:
    s = services(request).settings
    response.set_cookie(
        auth.SESSION_COOKIE,
        auth.session_token(secret_of(request), buyer.id, buyer.session_version, s.session_days),
        max_age=86400 * s.session_days,
        httponly=True,
        samesite="lax",
        secure=s.secure_cookies,
    )


def safe_next(value: str | None, ctx: Ctx) -> str:
    v = (value or "").strip()
    if v.startswith("/") and not v.startswith("//") and "\\" not in v:
        return v
    return ctx.url("/account")


async def setting(session: AsyncSession, key: str, default: str = "") -> str:
    row = await session.get(Setting, key)
    return row.value if row else default


async def delivery_fee(session: AsyncSession) -> int:
    raw = await setting(session, "delivery_fee_uzs", "0")
    return int(raw) if raw.isdigit() else 0


# Catalog queries


async def categories(session: AsyncSession) -> list[Category]:
    return list(
        (
            await session.scalars(
                select(Category)
                .where(Category.active.is_(True))
                .order_by(Category.sort, Category.id)
            )
        ).all()
    )


async def product_extras(session: AsyncSession, ids: list[int]) -> dict[str, dict[int, int]]:
    """Lesson and file counts per product, for cards."""
    out: dict[str, dict[int, int]] = {"lessons": {}, "files": {}}
    if not ids:
        return out
    for key, model in (("lessons", Lesson), ("files", ProductFile)):
        rows = await session.execute(
            select(model.product_id, func.count())
            .where(model.product_id.in_(ids))
            .group_by(model.product_id)
        )
        out[key] = {pid: n for pid, n in rows.all()}
    return out


async def variants_of(session: AsyncSession, product_id: int) -> list[Variant]:
    return list(
        (
            await session.scalars(
                select(Variant)
                .where(Variant.product_id == product_id, Variant.active.is_(True))
                .order_by(Variant.sort, Variant.id)
            )
        ).all()
    )


def in_stock(product: Product, variants: list[Variant]) -> bool:
    if product.kind != "physical":
        return True
    if variants:
        return any(v.stock is None or v.stock > 0 for v in variants)
    return product.stock is None or product.stock > 0


# Cart


@dataclass
class Line:
    product: Product
    variant: Variant | None
    qty: int
    unit: int
    owned: str | None  # 'bought' / 'plan' for digital products the buyer already has
    short: int | None  # pieces left when fewer than asked

    @property
    def total(self) -> int:
        return 0 if self.owned else self.unit * self.qty


async def resolve_cart(
    session: AsyncSession, cart: list[dict[str, int]], acc: Access
) -> list[Line]:
    out: list[Line] = []
    seen: set[tuple[int, int | None]] = set()
    for item in cart:
        key = (item["p"], item.get("v"))
        if key in seen:
            continue
        seen.add(key)
        p = await session.get(Product, item["p"])
        if p is None or p.status not in OPEN_PAGE:
            continue
        variant = None
        if p.kind == "physical":
            vs = await variants_of(session, p.id)
            if vs:
                variant = next((v for v in vs if v.id == item.get("v")), None)
                if variant is None:
                    continue
        qty = item["q"] if p.kind == "physical" else 1
        stock = variant.stock if variant else (p.stock if p.kind == "physical" else None)
        short = stock if stock is not None and stock < qty else None
        out.append(Line(p, variant, qty, p.price_uzs, acc.how(p), short))
    return out


def add_line(cart: list[dict[str, int]], pid: int, vid: int | None, qty: int) -> list[dict]:
    for line in cart:
        if line["p"] == pid and line.get("v") == vid:
            line["q"] = max(1, min(MAX_QTY, line["q"] + qty))
            return cart
    return (cart + [{"p": pid, "v": vid, "q": max(1, min(MAX_QTY, qty))}])[-MAX_CART_LINES:]


# Payment hand-off


async def start_payment(
    request: Request, ctx: Ctx, session: AsyncSession, order: Order, receipt: list[dict]
) -> str:
    """Open the payment page for `order` and return its address. `receipt` holds its fiscal
    receipt lines, one per item, each with its MXIK code."""
    svc = services(request)
    s = svc.settings
    buyer = ctx.buyer
    assert buyer is not None
    base = s.public_base_url.rstrip("/")
    customer: dict[str, Any] = {
        "external_id": buyer.external_id,
        "name": buyer.name,
        "phone": buyer.phone,
    }
    if buyer.email:
        customer["email"] = buyer.email
    cs = await svc.payments.create_checkout(
        {
            "mode": "payment",
            "amount": order.total_uzs * 100,
            "receipt_items": receipt,
            "description": f"promtchi store #{order.id}",
            "customer": customer,
            "client_reference_id": f"order-{order.id}",
            "success_url": f"{base}{ctx.url(f'/orders/{order.id}')}",
            "cancel_url": f"{base}{ctx.url('/cart')}",
            "lang": ctx.lang,
            "expires_in_minutes": 30,
            "metadata": {"order_id": str(order.id)},
        },
        idempotency_key=f"order-{order.id}",
    )
    order.checkout_session_id = cs.get("id")
    order.checkout_url = cs.get("url")
    await session.commit()
    return str(cs.get("url"))


async def receipt_lines(
    session: AsyncSession, lines_: list[Line], fee: int
) -> list[dict[str, Any]] | None:
    """One fiscal receipt line per paid item (and the delivery fee), each with its MXIK and
    package code, amounts in tiyin. None when any of them has no code: it may not be sold."""
    out: list[dict[str, Any]] = []
    for ln in lines_:
        if ln.total <= 0:
            continue
        code = mxik.for_product(ln.product)
        if code is None:
            return None
        name = loc(ln.product, "name", "uz")
        if ln.variant is not None:
            name = f"{name} ({ln.variant.name})"
        out.append(
            {
                "name": name[:255],
                "amount": ln.total * 100,
                "mxik_code": code[0],
                "package_code": code[1],
                "quantity": ln.qty,
            }
        )
    if fee > 0:
        code = await setting(session, "delivery_mxik_code", "")
        package = await setting(session, "delivery_package_code", "")
        if not code or not package:
            return None
        out.append(
            {
                "name": "Yetkazib beriş",
                "amount": fee * 100,
                "mxik_code": code,
                "package_code": package,
                "quantity": 1,
            }
        )
    return out


async def place_order(
    request: Request, ctx: Ctx, session: AsyncSession, lines_: list[Line], ship: dict | None
) -> Response:
    """Make the order for the lines the buyer does not have yet, then pay (or open it if free)."""
    buyer = ctx.buyer
    assert buyer is not None
    todo = [ln for ln in lines_ if not ln.owned]
    if not todo:
        return redirect(ctx.url("/account"))
    items_total = sum(ln.total for ln in todo)
    needs_delivery = any(ln.product.kind == "physical" for ln in todo)
    fee = await delivery_fee(session) if needs_delivery else 0
    if items_total + fee > 0 and not services(request).settings.payments_ready:
        return redirect(ctx.url("/cart") + "?err=payments_off")
    receipt = await receipt_lines(session, todo, fee)
    if receipt is None:
        # Something in the cart has no tax (MXIK) code: no receipt, so no sale.
        return redirect(ctx.url("/cart") + "?err=err_mxik")
    order = Order(
        buyer_id=buyer.id,
        status="pending",
        items_uzs=items_total,
        delivery_uzs=fee,
        total_uzs=items_total + fee,
        needs_delivery=needs_delivery,
        **(ship or {}),
    )
    session.add(order)
    await session.flush()
    for ln in todo:
        session.add(
            OrderItem(
                order_id=order.id,
                product_id=ln.product.id,
                variant_id=ln.variant.id if ln.variant else None,
                name=loc(ln.product, "name", "uz"),
                variant_name=ln.variant.name if ln.variant else None,
                unit_price_uzs=ln.unit,
                qty=ln.qty,
            )
        )
    await session.flush()
    if order.total_uzs == 0:
        await mark_paid(session, order, None)
        await session.commit()
        return redirect(ctx.url(f"/orders/{order.id}"))
    await session.commit()
    try:
        url = await start_payment(request, ctx, session, order, receipt)
    except PaymentError:
        order.status = "failed"
        await session.commit()
        return redirect(ctx.url("/cart") + "?err=pay_error")
    return redirect(url)


def register(app: FastAPI) -> None:
    def page(path: str, methods: tuple[str, ...] = ("GET",)):
        def deco(fn):
            for p in (path, "/ru" + path):
                app.add_api_route(
                    p, fn, methods=list(methods), include_in_schema=False, response_model=None
                )
            return fn

        return deco

    @app.get("/ru", include_in_schema=False)
    async def ru_root() -> RedirectResponse:
        return RedirectResponse("/ru/", status_code=301)

    # Catalog

    @page("/")
    async def index(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            products = list(
                (
                    await session.scalars(
                        select(Product)
                        .where(Product.status.in_(LISTED))
                        .order_by(Product.sort, Product.created_at.desc(), Product.id.desc())
                    )
                ).all()
            )
            cats = await categories(session)
            extras = await product_extras(session, [p.id for p in products])
            acc = await access_for(session, ctx.buyer.id if ctx.buyer else None)
            plans = (
                await session.scalars(
                    select(Plan).where(Plan.status == "live").order_by(Plan.sort, Plan.price_uzs)
                )
            ).all()
            counts = await plan_counts(session, list(plans))
            return render(
                request,
                ctx,
                "index.html",
                products=products,
                cats={c.id: c for c in cats},
                cat_list=[c for c in cats if any(p.category_id == c.id for p in products)],
                kinds=[
                    k
                    for k in ("digital", "course", "physical")
                    if any(p.kind == k for p in products)
                ],
                extras=extras,
                acc=acc,
                plans=plans,
                plan_counts=counts,
            )

    async def plan_counts(session: AsyncSession, plans: list[Plan]) -> dict[int, int]:
        if not plans:
            return {}
        rows = await session.execute(
            select(PlanProduct.plan_id, func.count())
            .join(Product, Product.id == PlanProduct.product_id)
            .where(PlanProduct.plan_id.in_([p.id for p in plans]), Product.status.in_(OPEN_PAGE))
            .group_by(PlanProduct.plan_id)
        )
        return {pid: n for pid, n in rows.all()}

    @page("/p/{slug}")
    async def product_page(request: Request, slug: str):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            p = await session.scalar(select(Product).where(Product.slug == slug))
            if p is None or p.status not in OPEN_PAGE:
                return await not_found(request, session, ctx)
            cat = await session.get(Category, p.category_id) if p.category_id else None
            images = (
                await session.scalars(
                    select(ProductImage)
                    .where(ProductImage.product_id == p.id)
                    .order_by(ProductImage.sort, ProductImage.id)
                )
            ).all()
            lessons = (
                await session.scalars(
                    select(Lesson).where(Lesson.product_id == p.id).order_by(Lesson.sort, Lesson.id)
                )
            ).all()
            pfiles = (
                await session.scalars(
                    select(ProductFile)
                    .where(ProductFile.product_id == p.id)
                    .order_by(ProductFile.sort, ProductFile.id)
                )
            ).all()
            variants = await variants_of(session, p.id)
            acc = await access_for(session, ctx.buyer.id if ctx.buyer else None)
            plans = await plans_with_product(session, p)
            related = (
                await session.scalars(
                    select(Product)
                    .where(Product.status.in_(LISTED), Product.id != p.id)
                    .where(
                        (Product.category_id == p.category_id)
                        if p.category_id
                        else (Product.kind == p.kind)
                    )
                    .order_by(Product.sort, Product.created_at.desc())
                    .limit(3)
                )
            ).all()
            cats = {c.id: c for c in await categories(session)}
            return render(
                request,
                ctx,
                "product.html",
                p=p,
                cat=cat,
                images=images,
                lessons=lessons,
                pfiles=pfiles,
                variants=variants,
                available=in_stock(p, variants),
                how=acc.how(p),
                plans=plans,
                plan_counts=await plan_counts(session, plans),
                related=related,
                cats=cats,
                extras=await product_extras(session, [x.id for x in related]),
                acc=acc,
                added=request.query_params.get("added") == "1",
            )

    @page("/plans")
    async def plans_page(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            plans = list(
                (
                    await session.scalars(
                        select(Plan)
                        .where(Plan.status == "live")
                        .order_by(Plan.sort, Plan.price_uzs)
                    )
                ).all()
            )
            acc = await access_for(session, ctx.buyer.id if ctx.buyer else None)
            return render(
                request,
                ctx,
                "plans.html",
                plans=plans,
                plan_counts=await plan_counts(session, plans),
                acc=acc,
            )

    @page("/plans/{slug}")
    async def plan_page(request: Request, slug: str):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            plan = await session.scalar(select(Plan).where(Plan.slug == slug))
            if plan is None or plan.status not in OPEN_PAGE:
                return await not_found(request, session, ctx)
            q = select(Product).where(Product.status.in_(LISTED), Product.kind != "physical")
            if not plan.includes_all:
                q = q.join(PlanProduct, PlanProduct.product_id == Product.id).where(
                    PlanProduct.plan_id == plan.id
                )
            products = (await session.scalars(q.order_by(Product.sort, Product.id))).all()
            acc = await access_for(session, ctx.buyer.id if ctx.buyer else None)
            mine = None
            if ctx.buyer:
                mine = await session.scalar(
                    select(Subscription)
                    .where(Subscription.buyer_id == ctx.buyer.id, Subscription.plan_id == plan.id)
                    .order_by(Subscription.id.desc())
                    .limit(1)
                )
            return render(
                request,
                ctx,
                "plan.html",
                plan=plan,
                products=products,
                cats={c.id: c for c in await categories(session)},
                extras=await product_extras(session, [x.id for x in products]),
                acc=acc,
                mine=mine,
                mine_open=bool(mine and sub_open(mine)),
                mine_renewing=bool(mine and mine.status in ("active", "past_due")),
                err=request.query_params.get("err"),
            )

    @page("/plans/{slug}/subscribe", ("POST",))
    async def subscribe(request: Request, slug: str):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            await form_of(request)
            plan = await session.scalar(select(Plan).where(Plan.slug == slug))
            if plan is None or plan.status not in OPEN_PAGE or not plan.payment_price_id:
                return redirect(ctx.url("/plans"))
            back = ctx.url(f"/plans/{plan.slug}")
            if ctx.buyer is None:
                return redirect(ctx.url("/login") + "?next=" + quote(back))
            buyer = ctx.buyer
            if not svc.settings.payments_ready:
                return redirect(back + "?err=payments_off")
            existing = (
                await session.scalars(
                    select(Subscription).where(
                        Subscription.buyer_id == buyer.id, Subscription.plan_id == plan.id
                    )
                )
            ).all()
            if any(s.status in ("active", "past_due") for s in existing):
                return redirect(ctx.url("/account"))
            base = svc.settings.public_base_url.rstrip("/")
            customer: dict[str, Any] = {
                "external_id": buyer.external_id,
                "name": buyer.name,
                "phone": buyer.phone,
            }
            if buyer.email:
                customer["email"] = buyer.email
            try:
                cs = await svc.payments.create_checkout(
                    {
                        "mode": "subscription",
                        "price_id": plan.payment_price_id,
                        "customer": customer,
                        "client_reference_id": f"plan-{plan.id}-buyer-{buyer.id}",
                        "success_url": f"{base}{ctx.url('/account')}?sub=started",
                        "cancel_url": f"{base}{back}",
                        "lang": ctx.lang,
                        "expires_in_minutes": 30,
                        "metadata": {"plan_id": str(plan.id), "buyer_id": str(buyer.id)},
                    },
                    # Same key for 10 minutes: a double click opens one session, not two.
                    idempotency_key=f"plan-{plan.id}-buyer-{buyer.id}-{int(time.time() // 600)}",
                )
            except PaymentError as exc:
                if exc.code == "subscription_exists":
                    return redirect(ctx.url("/account"))
                return redirect(back + "?err=pay_error")
            sub_id = cs.get("subscription_id")
            if sub_id:
                await apply_subscription(
                    session,
                    {
                        "id": sub_id,
                        "status": "incomplete",
                        "metadata": {"plan_id": str(plan.id), "buyer_id": str(buyer.id)},
                    }
                    if not any(s.payment_subscription_id == sub_id for s in existing)
                    else {"id": sub_id},
                )
                await session.commit()
            return redirect(str(cs.get("url")))

    # Cart and checkout

    @page("/cart")
    async def cart_page(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            acc = await access_for(session, ctx.buyer.id if ctx.buyer else None)
            lines_ = await resolve_cart(session, ctx.cart, acc)
            needs = any(ln.product.kind == "physical" and not ln.owned for ln in lines_)
            fee = await delivery_fee(session) if needs else 0
            items = sum(ln.total for ln in lines_)
            return render(
                request,
                ctx,
                "cart.html",
                lines=lines_,
                needs_delivery=needs,
                fee=fee,
                items_total=items,
                total=items + fee,
                delivery_note=await setting(session, f"delivery_note_{ctx.lang}")
                or await setting(session, "delivery_note_uz"),
                err=request.query_params.get("err"),
                payments_ready=services(request).settings.payments_ready,
            )

    @page("/cart/add", ("POST",))
    async def cart_add(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            form = await form_of(request)
            pid = form.get("product", "")
            p = await session.get(Product, int(pid)) if pid.isdigit() else None
            if p is None or p.status not in OPEN_PAGE:
                return redirect(ctx.url("/"))
            vid_raw = form.get("variant", "")
            vid = int(vid_raw) if vid_raw.isdigit() else None
            if p.kind == "physical":
                vs = await variants_of(session, p.id)
                if vs and vid not in {v.id for v in vs}:
                    return redirect(ctx.url(f"/p/{p.slug}"))
                if not vs:
                    vid = None
            else:
                vid = None
            qty_raw = form.get("qty", "1")
            qty = int(qty_raw) if qty_raw.isdigit() else 1
            cart = add_line(ctx.cart, p.id, vid, qty if p.kind == "physical" else 1)
            target = (
                ctx.url("/cart")
                if form.get("go") == "cart"
                else ctx.url(f"/p/{p.slug}") + "?added=1"
            )
            response = redirect(target)
            set_cart(response, request, cart)
            return response

    @page("/cart/update", ("POST",))
    async def cart_update(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
        form = await form_of(request)
        remove = form.get("remove", "")
        cart = []
        for i, line in enumerate(ctx.cart):
            if remove == str(i):
                continue
            raw = form.get(f"q{i}")
            if raw is not None and raw.isdigit():
                line["q"] = max(1, min(MAX_QTY, int(raw)))
            cart.append(line)
        response = redirect(ctx.url("/cart"))
        set_cart(response, request, cart)
        return response

    @page("/checkout", ("POST",))
    async def checkout(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            form = await form_of(request)
            if ctx.buyer is None:
                return redirect(ctx.url("/login") + "?next=" + quote(ctx.url("/cart")))
            acc = await access_for(session, ctx.buyer.id)
            lines_ = await resolve_cart(session, ctx.cart, acc)
            if not lines_:
                return redirect(ctx.url("/cart"))
            if any(ln.short is not None and not ln.owned for ln in lines_):
                return redirect(ctx.url("/cart"))
            ship = None
            if any(ln.product.kind == "physical" and not ln.owned for ln in lines_):
                phone = auth.normalize_phone(form.get("ship_phone"))
                ship = {
                    "ship_name": form.get("ship_name", "").strip()[:120],
                    "ship_phone": phone,
                    "ship_region": form.get("ship_region", "").strip()[:80],
                    "ship_address": form.get("ship_address", "").strip()[:500],
                    "ship_note": form.get("ship_note", "").strip()[:500] or None,
                }
                if not all((ship["ship_name"], phone, ship["ship_region"], ship["ship_address"])):
                    return redirect(ctx.url("/cart") + "?err=err_ship")
            return await place_order(request, ctx, session, lines_, ship)

    @page("/buy/{slug}", ("POST",))
    async def buy_now(request: Request, slug: str):
        """One digital product or course straight to payment (free ones open at once)."""
        async with services(request).maker() as session:
            ctx = await context(request, session)
            await form_of(request)
            p = await session.scalar(select(Product).where(Product.slug == slug))
            if p is None or p.status not in OPEN_PAGE:
                return redirect(ctx.url("/"))
            if p.kind == "physical":
                response = redirect(ctx.url("/cart"))
                set_cart(response, request, add_line(ctx.cart, p.id, None, 1))
                return response
            if ctx.buyer is None:
                back = ctx.url(f"/p/{p.slug}")
                return redirect(ctx.url("/login") + "?next=" + quote(back))
            acc = await access_for(session, ctx.buyer.id)
            line = Line(p, None, 1, p.price_uzs, acc.how(p), None)
            return await place_order(request, ctx, session, [line], None)

    @page("/orders/{order_id}")
    async def order_page(request: Request, order_id: int):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            if ctx.buyer is None:
                return redirect(ctx.url("/login") + "?next=" + quote(request.url.path))
            order = await session.get(Order, order_id)
            if order is None or order.buyer_id != ctx.buyer.id:
                return await not_found(request, session, ctx)
            if order.status in ("pending", "canceled") and order.checkout_session_id:
                try:
                    cs = await svc.payments.checkout(order.checkout_session_id)
                    await apply_checkout(session, order, cs)
                    await session.commit()
                except PaymentError:
                    pass
            items = (
                await session.scalars(select(OrderItem).where(OrderItem.order_id == order.id))
            ).all()
            products = {
                p.id: p
                for p in (
                    await session.scalars(
                        select(Product).where(Product.id.in_([i.product_id for i in items]))
                    )
                ).all()
            }
            response = render(
                request, ctx, "order.html", order=order, items=items, products=products
            )
            if order.status == "paid" and ctx.cart:
                bought = {(i.product_id, i.variant_id) for i in items}
                set_cart(
                    response,
                    request,
                    [ln for ln in ctx.cart if (ln["p"], ln.get("v")) not in bought],
                )
            return response

    # Accounts

    @page("/login")
    async def login_page(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            if ctx.buyer:
                return redirect(safe_next(request.query_params.get("next"), ctx))
            return render(
                request, ctx, "login.html", next=request.query_params.get("next", ""), err=None
            )

    @page("/login", ("POST",))
    async def login(request: Request):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            form = await form_of(request)
            phone = auth.normalize_phone(form.get("phone"))
            ip = request.client.host if request.client else "?"
            keys = (f"ip:{ip}",) + ((f"phone:{phone}",) if phone else ())
            err = None
            buyer = None
            if svc.limiter.blocked(*keys):
                err = "err_blocked"
            elif not secret_of(request):
                err = "err_form"
            else:
                buyer = (
                    await session.scalar(select(Buyer).where(Buyer.phone == phone))
                    if phone
                    else None
                )
                if buyer is None or not auth.check_password(
                    form.get("password", ""), buyer.password_hash
                ):
                    svc.limiter.fail(*keys)
                    err, buyer = "err_login", None
            if buyer is None:
                return render(
                    request,
                    ctx,
                    "login.html",
                    status_code=400,
                    next=form.get("next", ""),
                    err=err,
                    phone=form.get("phone", ""),
                )
            buyer.last_login_at = utcnow()
            await session.commit()
            if phone:
                svc.limiter.clear(f"phone:{phone}")
            response = redirect(safe_next(form.get("next"), ctx))
            login_cookie(response, request, buyer)
            return response

    @page("/register")
    async def register_page(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            if ctx.buyer:
                return redirect(safe_next(request.query_params.get("next"), ctx))
            return render(
                request,
                ctx,
                "register.html",
                next=request.query_params.get("next", ""),
                errs=[],
                values={},
            )

    @page("/register", ("POST",))
    async def register_post(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            form = await form_of(request)
            phone = auth.normalize_phone(form.get("phone"))
            name = form.get("name", "").strip()[:120]
            email = form.get("email", "").strip()[:255] or None
            password = form.get("password", "")
            errs = []
            if not name:
                errs.append("err_name")
            if not phone:
                errs.append("err_phone")
            if email and not EMAIL.match(email):
                errs.append("err_email")
            if len(password) < 8:
                errs.append("err_password")
            elif password != form.get("password2", ""):
                errs.append("err_password2")
            if not secret_of(request):
                errs.append("err_form")
            if phone and not errs:
                if await session.scalar(select(Buyer.id).where(Buyer.phone == phone)):
                    errs.append("err_exists")
            if errs:
                return render(
                    request,
                    ctx,
                    "register.html",
                    status_code=400,
                    next=form.get("next", ""),
                    errs=errs,
                    values={"name": name, "phone": form.get("phone", ""), "email": email or ""},
                )
            buyer = Buyer(
                phone=phone,
                name=name,
                email=email,
                password_hash=auth.hash_password(password),
                last_login_at=utcnow(),
            )
            session.add(buyer)
            await session.flush()
            audit(session, "buyer.registered", f"buyer-{buyer.id}")
            await session.commit()
            response = redirect(safe_next(form.get("next"), ctx))
            login_cookie(response, request, buyer)
            return response

    @page("/logout", ("POST",))
    async def logout(request: Request):
        await form_of(request)
        prefix = "/ru" if lang_of(request) == "ru" else ""
        response = redirect(prefix + "/")
        response.delete_cookie(auth.SESSION_COOKIE)
        return response

    @page("/account")
    async def account(request: Request):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            if ctx.buyer is None:
                return redirect(ctx.url("/login") + "?next=" + quote(request.url.path))
            buyer = ctx.buyer
            subs = list(
                (
                    await session.scalars(
                        select(Subscription)
                        .where(Subscription.buyer_id == buyer.id)
                        .order_by(Subscription.id.desc())
                    )
                ).all()
            )
            # A just-paid subscription may still be "incomplete" here if its webhook is late.
            for sub in subs:
                if sub.status == "incomplete" and svc.settings.payments_ready:
                    try:
                        obj = await svc.payments.subscription(sub.payment_subscription_id)
                        await apply_subscription(session, obj)
                    except PaymentError:
                        pass
            await session.commit()
            plans = {
                p.id: p
                for p in (
                    await session.scalars(
                        select(Plan).where(Plan.id.in_([s.plan_id for s in subs]))
                    )
                ).all()
            }
            acc = await access_for(session, buyer.id)
            q = select(Product).where(Product.kind != "physical")
            if not acc.all_digital:
                q = q.where(Product.id.in_(acc.bought | acc.via_plan))
            else:
                q = q.where(Product.status.in_(OPEN_PAGE) | Product.id.in_(acc.bought))
            items = (await session.scalars(q.order_by(Product.sort, Product.id))).all()
            items = [p for p in items if acc.can_open(p)]
            orders = (
                await session.scalars(
                    select(Order)
                    .where(Order.buyer_id == buyer.id, Order.status != "pending")
                    .order_by(Order.id.desc())
                    .limit(50)
                )
            ).all()
            return render(
                request,
                ctx,
                "account.html",
                subs=subs,
                plans=plans,
                items=items,
                acc=acc,
                orders=orders,
                extras=await product_extras(session, [p.id for p in items]),
                cats={c.id: c for c in await categories(session)},
                sub_open=sub_open,
                msg=request.query_params.get("sub"),
            )

    @page("/account/subscriptions/{sub_id}/cancel", ("POST",))
    async def cancel_sub(request: Request, sub_id: int):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            await form_of(request)
            if ctx.buyer is None:
                return redirect(ctx.url("/login"))
            sub = await session.get(Subscription, sub_id)
            if sub is None or sub.buyer_id != ctx.buyer.id:
                return redirect(ctx.url("/account"))
            try:
                obj = await svc.payments.cancel_subscription(sub.payment_subscription_id)
                await apply_subscription(session, obj)
                audit(session, "subscription.cancel_by_buyer", sub.payment_subscription_id)
                await session.commit()
            except PaymentError:
                return redirect(ctx.url("/account") + "?sub=cancel_failed")
            return redirect(ctx.url("/account") + "?sub=canceled")

    # Library: what the buyer may open

    async def openable(request: Request, session: AsyncSession, ctx: Ctx, slug: str):
        p = await session.scalar(select(Product).where(Product.slug == slug))
        if p is None or p.kind == "physical" or ctx.buyer is None:
            return None, None
        acc = await access_for(session, ctx.buyer.id)
        return (p, acc) if acc.can_open(p) else (None, acc)

    @page("/library/{slug}")
    async def library_item(request: Request, slug: str):
        return await library_view(request, slug, None)

    @page("/library/{slug}/lessons/{lesson_id}")
    async def library_lesson(request: Request, slug: str, lesson_id: int):
        return await library_view(request, slug, lesson_id)

    async def library_view(request: Request, slug: str, lesson_id: int | None):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            if ctx.buyer is None:
                return redirect(ctx.url("/login") + "?next=" + quote(request.url.path))
            p, _ = await openable(request, session, ctx, slug)
            if p is None:
                return render(request, ctx, "noaccess.html", status_code=403, slug=slug)
            lessons = list(
                (
                    await session.scalars(
                        select(Lesson)
                        .where(Lesson.product_id == p.id)
                        .order_by(Lesson.sort, Lesson.id)
                    )
                ).all()
            )
            pfiles = (
                await session.scalars(
                    select(ProductFile)
                    .where(ProductFile.product_id == p.id)
                    .order_by(ProductFile.sort, ProductFile.id)
                )
            ).all()
            sizes = {
                f.id: f.size_bytes
                for f in (
                    await session.scalars(
                        select(StoredFile).where(StoredFile.id.in_([x.file_id for x in pfiles]))
                    )
                ).all()
            }
            current = None
            if lessons:
                current = next((x for x in lessons if x.id == lesson_id), None) or (
                    lessons[0] if lesson_id is None else None
                )
                if current is None:
                    return await not_found(request, session, ctx)
            return render(
                request,
                ctx,
                "library.html",
                p=p,
                lessons=lessons,
                current=current,
                pfiles=pfiles,
                sizes=sizes,
            )

    @app.get("/download/{pf_id}", include_in_schema=False)
    async def download(request: Request, pf_id: int):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            pf = await session.get(ProductFile, pf_id)
            product = await session.get(Product, pf.product_id) if pf else None
            if pf is None or product is None:
                raise HTTPException(404)
            p, _ = await openable(request, session, ctx, product.slug)
            if p is None:
                raise HTTPException(403)
            f = await session.get(StoredFile, pf.file_id)
        return file_response(svc, f, attachment=True)

    @app.get("/lesson-file/{lesson_id}", include_in_schema=False)
    async def lesson_file(request: Request, lesson_id: int):
        svc = services(request)
        async with svc.maker() as session:
            ctx = await context(request, session)
            lesson = await session.get(Lesson, lesson_id)
            product = await session.get(Product, lesson.product_id) if lesson else None
            if lesson is None or product is None or not lesson.file_id:
                raise HTTPException(404)
            if not lesson.is_preview:
                p, _ = await openable(request, session, ctx, product.slug)
                if p is None:
                    raise HTTPException(403)
            f = await session.get(StoredFile, lesson.file_id)
        return file_response(svc, f, attachment=True)

    @app.get("/media/{file_id}", include_in_schema=False)
    async def media(request: Request, file_id: str):
        svc = services(request)
        async with svc.maker() as session:
            f = await session.get(StoredFile, file_id)
        if f is None or not f.is_public:
            raise HTTPException(404)
        response = file_response(svc, f, attachment=False)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    def file_response(svc, f: StoredFile | None, attachment: bool) -> StreamingResponse:
        if f is None or f.status != "ready":
            raise HTTPException(404)
        disposition = "attachment" if attachment else "inline"
        return StreamingResponse(
            files.stream(svc.maker, f),
            media_type=f.content_type,
            headers={
                "Content-Length": str(f.size_bytes),
                "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(f.filename)}",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # Info pages

    @page("/support")
    async def support(request: Request):
        async with services(request).maker() as session:
            ctx = await context(request, session)
            return render(request, ctx, "support.html")

    def legal_page(name: str):
        async def view(request: Request):
            async with services(request).maker() as session:
                ctx = await context(request, session)
            src = legal.PAGES[name][ctx.lang]
            fill = {
                "operator": legal.OPERATOR[ctx.lang],
                "updated": legal.UPDATED,
                "email": services(request).settings.contact_email,
            }
            doc = {
                "title": src["title"],
                "lead": src["lead"],
                "sections": [(h, [p.format(**fill) for p in ps]) for h, ps in src["sections"]],
            }
            return render(
                request,
                ctx,
                "legal.html",
                doc=doc,
                operator=legal.OPERATOR[ctx.lang],
                details=legal.OPERATOR_DETAILS,
            )

        return view

    page("/terms")(legal_page("terms"))
    page("/privacy")(legal_page("privacy"))

    @app.get("/robots.txt", include_in_schema=False)
    async def robots(request: Request):
        base = services(request).settings.public_base_url.rstrip("/")
        body = (
            "User-agent: *\nDisallow: /account\nDisallow: /library\nDisallow: /orders\n"
            "Disallow: /cart\nDisallow: /api/\n"
            f"Sitemap: {base}/sitemap.xml\n"
        )
        return Response(body, media_type="text/plain")

    @app.get("/sitemap.xml", include_in_schema=False)
    async def sitemap(request: Request):
        svc = services(request)
        base = svc.settings.public_base_url.rstrip("/")
        async with svc.maker() as session:
            slugs = (
                await session.scalars(select(Product.slug).where(Product.status.in_(LISTED)))
            ).all()
            plan_slugs = (
                await session.scalars(select(Plan.slug).where(Plan.status == "live"))
            ).all()
        paths = ["/", "/plans", "/support", "/terms", "/privacy"]
        paths += [f"/p/{s}" for s in slugs] + [f"/plans/{s}" for s in plan_slugs]
        urls = "".join(
            f"<url><loc>{escape(base + pre + p)}</loc></url>" for p in paths for pre in ("", "/ru")
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
        )
        return Response(xml, media_type="application/xml")

    async def not_found(request: Request, session: AsyncSession, ctx: Ctx) -> HTMLResponse:
        return render(request, ctx, "404.html", status_code=404)

    @app.exception_handler(404)
    async def not_found_handler(request: Request, exc: Exception):
        if request.url.path.startswith(("/api/", "/hooks/", "/static/", "/media/")):
            detail = getattr(exc, "detail", "Not Found")
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": detail}, status_code=404)
        async with services(request).maker() as session:
            ctx = await context(request, session)
            return await not_found(request, session, ctx)
