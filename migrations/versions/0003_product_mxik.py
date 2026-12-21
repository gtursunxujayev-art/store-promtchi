"""MXIK (tax classifier) code per product, for the fiscal receipt of each sale.

Additive: two nullable columns. NULL means "the code of the product's kind" (store/mxik.py).
Downgrade drops only these two columns.

Revision ID: 0003_product_mxik
Revises: 0002_test_payments
Create Date: 2026-12-21 10:30:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_product_mxik"
down_revision: str | Sequence[str] | None = "0002_test_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("products", sa.Column("mxik_code", sa.String(17), nullable=True))
    op.add_column("products", sa.Column("package_code", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "package_code")
    op.drop_column("products", "mxik_code")
