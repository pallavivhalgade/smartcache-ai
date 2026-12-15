"""Real PostgreSQL extension, migration, type, and transaction verification."""

from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, text

from app.crud import create_tenant, get_tenant
from app.database import session_scope
from app.models import Base, CacheEntry, Tenant


def test_pgvector_is_enabled_and_embedding_column_is_nullable_vector(database_engine):
    with database_engine.connect() as connection:
        assert connection.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
        row = connection.execute(text(
            "SELECT udt_name, is_nullable FROM information_schema.columns "
            "WHERE table_name='cache_entries' AND column_name='embedding' AND table_schema='public'"
        )).one()
        assert row == ("vector", "YES")


def test_migration_round_trip_and_model_agreement(database_engine):
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with database_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "base")
        assert "cache_entries" not in inspect(connection).get_table_names()
        assert "tenants" not in inspect(connection).get_table_names()
        command.upgrade(config, "head")
        assert {"tenants", "cache_entries"} <= set(inspect(connection).get_table_names())
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_session_scope_commits(database_engine):
    with session_scope(database_engine) as session:
        tenant = create_tenant(session, "Fictional Commit Test")
        tenant_id = tenant.id
    try:
        with session_scope(database_engine) as session:
            assert get_tenant(session, tenant_id).name == "Fictional Commit Test"
    finally:
        with session_scope(database_engine) as session:
            session.delete(get_tenant(session, tenant_id))


def test_session_scope_rolls_back(database_engine):
    tenant_id = uuid4()
    with pytest.raises(RuntimeError, match="fictional transaction failure"):
        with session_scope(database_engine) as session:
            session.add(Tenant(id=tenant_id, name="Fictional Rollback Test"))
            session.flush()
            raise RuntimeError("fictional transaction failure")
    with session_scope(database_engine) as session:
        assert get_tenant(session, tenant_id) is None


def test_test_database_has_no_leftover_fixture_records(database_session):
    assert list(database_session.scalars(select(Tenant))) == []
    assert list(database_session.scalars(select(CacheEntry))) == []


def test_exact_migration_preserves_preexisting_storage_rows(database_engine):
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    tenant_id, entry_id = uuid4(), uuid4()
    with database_engine.connect() as connection:
        transaction = connection.begin()
        try:
            config.attributes["connection"] = connection
            command.downgrade(config, "0001_storage_foundation")
            connection.execute(text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
                               {"id": tenant_id, "name": "Fictional Migration Preservation"})
            connection.execute(text(
                "INSERT INTO cache_entries (id, tenant_id, question, answer) "
                "VALUES (:id, :tenant_id, :question, :answer)"
            ), {"id": entry_id, "tenant_id": tenant_id,
                "question": "A fictional old question?", "answer": "An old fictional answer."})
            command.upgrade(config, "head")
            row = connection.execute(text(
                "SELECT answer, exact_key, expires_at FROM cache_entries WHERE id=:id"
            ), {"id": entry_id}).one()
            assert row == ("An old fictional answer.", None, None)
        finally:
            transaction.rollback()


def test_semantic_migration_preserves_existing_exact_hit(database_engine, monkeypatch):
    from app.exact_cache import ExactCache, prepare_scope
    from app.embeddings import QuestionEmbedding
    from app.semantic_cache import SemanticCache

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    tenant_id, entry_id = uuid4(), uuid4()
    monkeypatch.setenv("CACHE_TENANT_ID", str(tenant_id))
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    monkeypatch.setenv("OPENAI_EMBEDDING_DIMENSIONS", "3")
    scope, _ = prepare_scope("How do I return unworn shoes?")
    with database_engine.connect() as connection:
        transaction = connection.begin()
        try:
            config.attributes["connection"] = connection
            command.downgrade(config, "0002_exact_cache")
            connection.execute(text("INSERT INTO tenants (id, name) VALUES (:id, 'Fictional Exact Migration')"), {"id": tenant_id})
            connection.execute(text(
                "INSERT INTO cache_entries (id, tenant_id, question, answer, exact_key, expires_at) "
                "VALUES (:id, :tenant, :question, :answer, :key, clock_timestamp() + interval '1 hour')"
            ), {"id": entry_id, "tenant": tenant_id, "question": scope.question,
                "answer": scope.approved_answer, "key": scope.exact_key})
            command.upgrade(config, "head")
            row = connection.execute(text(
                "SELECT exact_key, embedding_model, embedding_dimensions, semantic_context_key "
                "FROM cache_entries WHERE id=:id"
            ), {"id": entry_id}).one()
            assert row == (scope.exact_key, None, None, None)
            # Bind the store to this outer transaction to see the uncommitted
            # migration fixture without persisting any sample records.
            from contextlib import contextmanager
            from sqlalchemy.orm import Session

            @contextmanager
            def migrated_session(engine):
                with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
                    with session.begin():
                        yield session

            monkeypatch.setattr("app.exact_cache.session_scope", migrated_session)
            monkeypatch.setattr("app.semantic_cache.session_scope", migrated_session)
            # Disposal must not close the externally held test connection.
            assert ExactCache(lambda: database_engine).lookup(scope) == scope.approved_answer
            vector = QuestionEmbedding((1.0, 0.0, 0.0), "text-embedding-3-small", 3)
            assert SemanticCache(lambda: database_engine).candidates(scope, vector) == []
        finally:
            transaction.rollback()
