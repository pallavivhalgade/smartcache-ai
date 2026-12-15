"""Tenant-owned answer storage with exact and compatible embedding metadata."""

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (CheckConstraint("length(btrim(name)) > 0", name="ck_tenant_name_nonblank"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    entries: Mapped[list["CacheEntry"]] = relationship(back_populates="tenant", passive_deletes="all")


class CacheEntry(Base):
    __tablename__ = "cache_entries"
    __table_args__ = (
        CheckConstraint("length(btrim(question)) > 0", name="ck_entry_question_nonblank"),
        CheckConstraint("length(btrim(answer)) > 0", name="ck_entry_answer_nonblank"),
        CheckConstraint(
            "(input_tokens IS NULL AND output_tokens IS NULL AND total_tokens IS NULL) OR "
            "(input_tokens IS NOT NULL AND output_tokens IS NOT NULL AND total_tokens IS NOT NULL "
            "AND input_tokens >= 0 AND output_tokens >= 0 AND total_tokens >= 0)", name="ck_entry_usage"
        ),
        CheckConstraint(
            "(exact_key IS NULL AND expires_at IS NULL) OR "
            "(exact_key IS NOT NULL AND expires_at IS NOT NULL)", name="ck_entry_exact_metadata"
        ),
        UniqueConstraint("tenant_id", "exact_key", name="uq_entry_tenant_exact_key"),
        CheckConstraint(
            "(embedding_model IS NULL AND embedding_dimensions IS NULL AND embedding_version IS NULL) OR "
            "(embedding IS NOT NULL AND embedding_model IS NOT NULL AND embedding_dimensions > 0 "
            "AND embedding_dimensions IS NOT NULL AND embedding_version IS NOT NULL "
            "AND semantic_context_key IS NOT NULL AND exact_key IS NOT NULL "
            "AND vector_dims(embedding) = embedding_dimensions)", name="ck_entry_embedding_metadata"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    question: Mapped[str] = mapped_column(String(2000), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    exact_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    semantic_context_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    tenant: Mapped[Tenant] = relationship(back_populates="entries")


class RuntimeIdentity(Base):
    """Provisioned by an administrator; runtime cannot edit its tenant binding."""
    __tablename__ = "runtime_identities"
    role_name: Mapped[str] = mapped_column(String(63), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False)


class PublicDemoBucket(Base):
    """Shared anonymous demo quotas; no visitor addresses, questions or secrets."""
    __tablename__ = "public_demo_buckets"
    __table_args__ = (CheckConstraint("used >= 1", name="ck_demo_used_positive"),)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"), primary_key=True)
    window_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
