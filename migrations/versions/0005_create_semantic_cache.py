"""create semantic_cache and allow semantic-hit in usage_records.cache"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CACHE_KNOWN = op.f("ck_usage_records_cache_known")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.drop_constraint(CACHE_KNOWN, "usage_records", type_="check")
    op.create_check_constraint(
        CACHE_KNOWN, "usage_records", "cache IN ('hit', 'semantic-hit', 'miss', 'bypass')"
    )
    op.create_table(
        "semantic_cache",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("key_id", sa.Uuid(), nullable=False),
        sa.Column("alias", sa.String(length=100), nullable=False),
        sa.Column("context_hash", sa.String(length=64), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(dim=1024), nullable=False),
        sa.Column("answer", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["key_id"], ["api_keys.id"], name=op.f("fk_semantic_cache_key_id_api_keys")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_semantic_cache")),
    )
    op.create_index(
        op.f("ix_semantic_cache_key_id_alias_context_hash"),
        "semantic_cache",
        ["key_id", "alias", "context_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_semantic_cache_expires_at"), "semantic_cache", ["expires_at"], unique=False
    )
    op.create_index(
        "ix_semantic_cache_embedding",
        "semantic_cache",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_semantic_cache_embedding", table_name="semantic_cache")
    op.drop_index(op.f("ix_semantic_cache_expires_at"), table_name="semantic_cache")
    op.drop_index(op.f("ix_semantic_cache_key_id_alias_context_hash"), table_name="semantic_cache")
    op.drop_table("semantic_cache")
    op.execute("UPDATE usage_records SET cache = 'hit' WHERE cache = 'semantic-hit'")
    op.drop_constraint(CACHE_KNOWN, "usage_records", type_="check")
    op.create_check_constraint(CACHE_KNOWN, "usage_records", "cache IN ('hit', 'miss', 'bypass')")
