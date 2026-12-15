"""Tenant-scoped storage operations. Caller owns the transaction, not this file."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CacheEntry, Tenant


def _text(value: str, maximum: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A nonblank text value is required")
    value = value.strip()
    if maximum is not None and len(value) > maximum:
        raise ValueError("Text exceeds the supported length")
    return value


def create_tenant(session: Session, name: str) -> Tenant:
    tenant = Tenant(name=_text(name, 200))
    session.add(tenant)
    session.flush()
    return tenant


def get_tenant(session: Session, tenant_id: UUID) -> Tenant | None:
    return session.get(Tenant, tenant_id)


def list_tenants(session: Session, limit: int = 100, offset: int = 0) -> list[Tenant]:
    _page(limit, offset)
    return list(session.scalars(select(Tenant).order_by(Tenant.created_at, Tenant.id).limit(limit).offset(offset)))


def rename_tenant(session: Session, tenant_id: UUID, name: str) -> Tenant | None:
    tenant = get_tenant(session, tenant_id)
    if tenant is not None:
        tenant.name = _text(name, 200)
        session.flush()
    return tenant


def delete_tenant(session: Session, tenant_id: UUID) -> bool:
    tenant = get_tenant(session, tenant_id)
    if tenant is None:
        return False
    session.delete(tenant)
    # PostgreSQL rejects this when the tenant still owns entries.
    session.flush()
    return True


def create_cache_entry(session: Session, tenant_id: UUID, question: str, answer: str) -> CacheEntry:
    entry = CacheEntry(tenant_id=tenant_id, question=_text(question, 2000), answer=_text(answer))
    session.add(entry)
    session.flush()
    return entry


def get_cache_entry(session: Session, tenant_id: UUID, entry_id: UUID) -> CacheEntry | None:
    return session.scalar(select(CacheEntry).where(CacheEntry.tenant_id == tenant_id, CacheEntry.id == entry_id))


def list_cache_entries(session: Session, tenant_id: UUID, limit: int = 100, offset: int = 0) -> list[CacheEntry]:
    _page(limit, offset)
    return list(session.scalars(
        select(CacheEntry).where(CacheEntry.tenant_id == tenant_id)
        .order_by(CacheEntry.created_at, CacheEntry.id).limit(limit).offset(offset)
    ))


def update_cache_entry(
    session: Session, tenant_id: UUID, entry_id: UUID, *, question: str, answer: str
) -> CacheEntry | None:
    entry = get_cache_entry(session, tenant_id, entry_id)
    if entry is not None:
        entry.question = _text(question, 2000)
        entry.answer = _text(answer)
        # Generic edits are not an approved cache admission operation.
        entry.exact_key = None
        entry.expires_at = None
        entry.embedding = None
        entry.semantic_context_key = None
        entry.embedding_model = None
        entry.embedding_dimensions = None
        entry.embedding_version = None
        entry.input_tokens = None
        entry.output_tokens = None
        entry.total_tokens = None
        session.flush()
    return entry


def delete_cache_entry(session: Session, tenant_id: UUID, entry_id: UUID) -> bool:
    entry = get_cache_entry(session, tenant_id, entry_id)
    if entry is None:
        return False
    session.delete(entry)
    session.flush()
    return True


def _page(limit: int, offset: int) -> None:
    if not 1 <= limit <= 1000 or offset < 0:
        raise ValueError("Limit must be 1–1000 and offset must be nonnegative")
