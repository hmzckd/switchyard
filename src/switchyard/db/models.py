import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class ApiKey(Base):
    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint("rpm_limit > 0", name="rpm_limit_positive"),
        CheckConstraint("daily_token_limit > 0", name="daily_token_limit_positive"),
        CheckConstraint("max_concurrent_streams > 0", name="max_concurrent_streams_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    name: Mapped[str] = mapped_column(String(100))
    key_prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    allowed_aliases: Mapped[list[str]] = mapped_column(ARRAY(Text))
    rpm_limit: Mapped[int]
    daily_token_limit: Mapped[int] = mapped_column(BigInteger)
    max_concurrent_streams: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UsageRecord(Base):
    __tablename__ = "usage_records"
    __table_args__ = (
        CheckConstraint("status IN ('ok', 'error', 'cancelled', 'limited')", name="status_known"),
        CheckConstraint("cache IN ('hit', 'semantic-hit', 'miss', 'bypass')", name="cache_known"),
        Index(None, "key_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    request_id: Mapped[str] = mapped_column(String(64))
    key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_keys.id"))
    alias: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(200))
    prompt_tokens: Mapped[int]
    completion_tokens: Mapped[int]
    tokens_estimated: Mapped[bool]
    cost_micro_usd: Mapped[int] = mapped_column(BigInteger)
    reference_cost_micro_usd: Mapped[int] = mapped_column(BigInteger)
    ttft_ms: Mapped[int | None]
    duration_ms: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    fallback_used: Mapped[bool] = mapped_column(server_default=false())
    cache: Mapped[str] = mapped_column(String(16), server_default="bypass")
    saved_micro_usd: Mapped[int] = mapped_column(BigInteger, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


EMBEDDING_DIMENSIONS = 1024


class SemanticCacheEntry(Base):
    __tablename__ = "semantic_cache"
    __table_args__ = (
        Index(None, "key_id", "alias", "context_hash"),
        Index(None, "expires_at"),
        Index(
            "ix_semantic_cache_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_keys.id"))
    alias: Mapped[str] = mapped_column(String(100))
    context_hash: Mapped[str] = mapped_column(String(64))
    question: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    answer: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
