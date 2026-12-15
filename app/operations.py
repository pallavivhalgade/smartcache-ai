"""Scoped maintenance, least-privilege checks, and content-free local counters."""

from collections import Counter
from threading import Lock

from sqlalchemy import delete, func, text
from sqlalchemy.exc import SQLAlchemyError

from app.database import create_database_engine, session_scope
from app.models import CacheEntry


counts = Counter()
_lock = Lock()


def record(outcome):
    with _lock:
        counts[outcome] += 1


def snapshot():
    with _lock:
        return dict(counts)


def check_runtime(connection):
    """Reject bootstrap/superuser accounts and incomplete security migrations."""
    safe = connection.scalar(text(
        "SELECT NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication "
        "FROM pg_roles WHERE rolname=current_user"))
    tables = connection.scalar(text(
        "SELECT count(*) FROM pg_class WHERE oid IN ('tenants'::regclass, 'cache_entries'::regclass, "
        "'runtime_identities'::regclass, 'public_demo_buckets'::regclass) AND relrowsecurity AND relforcerowsecurity "
        "AND relowner <> (SELECT oid FROM pg_roles WHERE rolname=current_user)"))
    if not safe or tables != 4:
        raise SQLAlchemyError("Restricted runtime database role required")


def runtime_engine():
    engine = create_database_engine()
    try:
        with engine.connect() as connection:
            check_runtime(connection)
        return engine
    except BaseException:
        engine.dispose()
        raise


def prune(engine, tenant_id, *, invalidate=False):
    """Operator-only CLI operation; no HTTP deletion endpoint."""
    with session_scope(engine, tenant_id) as session:
        query = delete(CacheEntry).where(CacheEntry.tenant_id == tenant_id)
        if not invalidate:
            query = query.where(CacheEntry.expires_at <= func.clock_timestamp())
        return session.execute(query).rowcount
