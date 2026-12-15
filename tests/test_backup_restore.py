"""Logical restore rehearsal in an owned disposable cluster, never the hosted DB."""

from uuid import uuid4

from sqlalchemy import text

from app.database import create_database_engine
from evaluation.postgres import IsolatedPostgres


def test_logical_backup_restores_data_constraints_and_security_flags(request):
    import pytest
    if not request.config.getoption("--run-postgres"):
        pytest.skip("Requires isolated real PostgreSQL")
    with IsolatedPostgres() as database:
        tenant, entry = uuid4(), uuid4()
        with database.engine.begin() as connection:
            connection.execute(text("INSERT INTO tenants(id,name) VALUES (:id,'Fictional restore rehearsal')"), {"id": tenant})
            connection.execute(text("INSERT INTO cache_entries(id,tenant_id,question,answer) VALUES (:id,:tenant,'Fictional question','Fictional answer')"),
                               {"id": entry, "tenant": tenant})
        database.run("exec", "-T", "postgres-test", "pg_dump", "-U", "smartcache_test", "-d", "smartcache_test",
                     "--format=custom", "--file=/tmp/smartcache.backup", "--no-owner", "--no-acl")
        database.run("exec", "-T", "postgres-test", "createdb", "-U", "smartcache_test", "smartcache_restore")
        database.run("exec", "-T", "postgres-test", "pg_restore", "-U", "smartcache_test", "-d", "smartcache_restore",
                     "--no-owner", "--no-acl", "/tmp/smartcache.backup")
        restored = create_database_engine(database.settings.model_copy(update={"name": "smartcache_restore"}))
        try:
            with restored.connect() as connection:
                assert connection.execute(text("SELECT tenant_id,answer FROM cache_entries WHERE id=:id"), {"id": entry}).one() == (tenant, "Fictional answer")
                assert connection.scalar(text("SELECT count(*) FROM pg_class WHERE relname IN ('tenants','cache_entries','runtime_identities') AND relrowsecurity AND relforcerowsecurity")) == 3
                assert connection.scalar(text("SELECT count(*) FROM pg_constraint WHERE conrelid='cache_entries'::regclass AND contype='f'")) == 1
                assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0005_public_demo"
        finally:
            restored.dispose()
