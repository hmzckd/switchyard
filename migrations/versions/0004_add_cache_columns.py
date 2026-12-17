"""add usage_records.cache and saved_micro_usd"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "usage_records",
        sa.Column("cache", sa.String(length=16), server_default="bypass", nullable=False),
    )
    op.add_column(
        "usage_records",
        sa.Column("saved_micro_usd", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_usage_records_cache_known"),
        "usage_records",
        "cache IN ('hit', 'miss', 'bypass')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_usage_records_cache_known"), "usage_records", type_="check")
    op.drop_column("usage_records", "saved_micro_usd")
    op.drop_column("usage_records", "cache")
