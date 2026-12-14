# Project notes for Claude

- promtchi store (store.promtchi.uz): prompt PDFs, Claude skills, courses, merch and monthly
  plans. FastAPI + SQLAlchemy async + Alembic + PostgreSQL, server-rendered Jinja pages styled
  like widget.promtchi.uz (`gtursunxujayev-art/widget-promtchi`). Package `store` in `src/`.
- One shop, not multi-tenant. Buyers sign in with phone + password. Access is never stored: it is
  read from paid orders and open subscriptions (`store/access.py`).
- Payments only through payment.promtchi.uz API v2 (`store/payments.py`): one-time checkout
  sessions with `amount` for orders, `mode=subscription` with the plan's `payment_price_id` for
  plans. Events arrive at `/hooks/payments` (HMAC `Promtchi-Signature`).
- Managed from admin.promtchi.uz (`gtursunxujayev-art/admin-promtchi`) through `/api/admin/*`;
  the admin panel also creates each plan's recurring price at the payment service.
- Files live in Postgres in 256 KB chunks (`file_chunks`), so the daily DB backup covers them.
  Keep every record and request under 512 KB. Migrations additive only; never delete sold data.
- Uzbek UI text uses the new Latin alphabet (ş ç ö ğ ʼ); `tests/test_i18n.py` checks it. Russian
  is second, at `/ru/`.
- Tests: `pytest -q` (SQLite) and with `TEST_DATABASE_URL` (PostgreSQL). Never commit `.env`.
