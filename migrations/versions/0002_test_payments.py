"""Test marker on orders and subscriptions (payments made with the payment service's test keys).

Additive: two nullable columns. NULL means "not known yet"; the store asks the payment service
and fills them in. Downgrade drops only these two columns.

Revision ID: 0002_test_payments
Revises: 0001_initial
Create Date: 2026-12-17 18:40:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_test_payments"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("test", sa.Boolean(), nullable=True))
    op.add_column("subscriptions", sa.Column("test", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("subscriptions", "test")
    op.drop_column("orders", "test")
