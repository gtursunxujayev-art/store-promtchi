# promtchi store

The promtchi shop at **store.promtchi.uz**: prompt PDFs, Claude skills, online courses, merch,
and monthly plans that open several products at once. Same look as the widgets catalog
(widget.promtchi.uz). Uzbek at `/`, Russian at `/ru/`.

## What buyers get

- **Catalog** with search, category and type filters; a page per product (cover and gallery,
  description, what's inside, course syllabus with a free preview lesson, which plans include it).
- **Three kinds of product**
  - *digital*: downloadable files (PDF, zip, …), open right after payment;
  - *course*: lessons (an embedded YouTube/Vimeo video, text, an optional file) plus files;
  - *physical* (merch): sizes or variants with stock, delivery address at checkout, delivery fee.
- **Cart and checkout**: one payment for the whole cart on payment.promtchi.uz (Uzcard/Humo via
  Atmos). Free products open at once. Products the buyer already has are left out of the order.
- **Monthly plans**: the whole store (every digital product and course, present and future) or a
  chosen set. Paid monthly by card auto-payment; the buyer can turn auto-payment off, and access
  stays until the paid month ends. Merch is never part of a plan.
- **Account**: sign up with phone + password. "My library" lists everything the buyer can open,
  their subscriptions and orders with delivery status.

## How it is built

- FastAPI, SQLAlchemy (async), Alembic, PostgreSQL; Jinja pages; no front-end build.
- Access is computed from paid orders and open subscriptions every time (`store/access.py`), so a
  refund or an ended subscription closes access with nothing else to update.
- Files are kept in Postgres in 256 KB chunks: one daily database backup covers everything.
  Downloads check access and stream chunk by chunk. Cover images are public and cached.
- Payments: the store is one service at the payment service (API v2, `store/payments.py`).
  Orders open a `mode=payment` checkout session with the order total; plans open a
  `mode=subscription` session with the plan's recurring price. The payment service sends events to
  `/hooks/payments` (signature checked, each event handled once); the order and account pages also
  ask the payment service directly when an event is late.
- Admin: `/api/admin/*` with `ADMIN_API_KEY`, used by admin.promtchi.uz (products, categories,
  uploads, lessons, variants, plans, orders and delivery status, buyers and password reset,
  delivery settings, audit log). Sold products are archived, never deleted.

## Run locally

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp .env.example .env          # fill in, SECURE_COOKIES=false for http://localhost
alembic upgrade head
uvicorn --factory store.app:app_factory --reload --port 8000
pytest -q                                            # SQLite
TEST_DATABASE_URL=postgresql://... pytest -q         # PostgreSQL
```

## Deploy (Railway, project valiant-empathy)

1. Service from this repo (Dockerfile; migrations run on start; health check `/health`) and a
   PostgreSQL service in the same project. Turn on the Postgres service's daily backups.
2. Variables: `DATABASE_URL` (reference the Postgres service), `PUBLIC_BASE_URL`
   (`https://store.promtchi.uz`), `SESSION_SECRET`, `ADMIN_API_KEY`, `PAYMENT_API_KEY`,
   `PAYMENT_SIGNING_SECRET`, `PAYMENT_WEBHOOK_SECRET`.
3. At the payment service: a service `store` (kind `website`) with return host
   `store.promtchi.uz`, webhook `https://store.promtchi.uz/hooks/payments` and
   `allow_custom_amount` on (orders send their own total).
4. Custom domain `store.promtchi.uz`: CNAME + `_railway-verify` TXT at the DNS provider.
5. `/health` lists any variable still missing.
