"""Local operator commands. Credentials are read from environment, never printed."""

import argparse
import os
from pathlib import Path
import re
from uuid import UUID

from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.database import create_database_engine
from app.models import RuntimeIdentity, Tenant


def provision(engine, tenant_id, role, password):
    """Administrator creates one restricted login and its immutable tenant binding."""
    tenant_id = UUID(str(tenant_id))
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,62}", role) or len(password) < 32:
        raise ValueError("Use a simple runtime role name and a password of at least 32 characters")
    with engine.begin() as connection:
        is_admin = connection.scalar(text("SELECT rolsuper OR (rolcreaterole AND rolbypassrls) FROM pg_roles WHERE rolname=current_user"))
        if not is_admin:
            raise ValueError("Provisioning requires a bootstrap administrator with role creation and RLS bypass")
        connection.execute(insert(Tenant).values(id=tenant_id, name="Fictional Northstar Gear")
                           .on_conflict_do_nothing(index_elements=[Tenant.id]))
        existing = connection.execute(text("SELECT oid, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolreplication "
                                           "FROM pg_roles WHERE rolname=:role"), {"role": role}).first()
        if existing:
            bound = connection.scalar(select(RuntimeIdentity.tenant_id).where(RuntimeIdentity.role_name == role))
            memberships = connection.scalar(text("SELECT count(*) FROM pg_auth_members WHERE member=:oid"), {"oid": existing.oid})
            owns = connection.scalar(text("SELECT count(*) FROM pg_class WHERE relowner=:oid"), {"oid": existing.oid})
            if bound != tenant_id or any(existing[1:]) or memberships or owns:
                raise ValueError("Refusing to reuse a privileged, unbound, or differently bound role")
        # psycopg safely quotes identifiers/literals. Never format shell strings or log SQL.
        raw = connection.connection.driver_connection
        with raw.cursor() as cursor:
            # Managed administrators may rotate a safe role's password without
            # permission to ALTER superuser-only flags, even to their current value.
            statement = ("ALTER ROLE {} LOGIN PASSWORD {}" if existing else
                         "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
            cursor.execute(sql.SQL(statement).format(
                sql.Identifier(role), sql.Literal(password)))
            dbname = connection.scalar(text("SELECT current_database()"))
            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), sql.Identifier(role)))
            cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
            cursor.execute(sql.SQL("GRANT SELECT ON tenants, runtime_identities TO {}").format(sql.Identifier(role)))
            cursor.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON cache_entries, public_demo_buckets TO {}").format(sql.Identifier(role)))
        connection.execute(insert(RuntimeIdentity).values(role_name=role, tenant_id=tenant_id)
                           .on_conflict_do_nothing(index_elements=[RuntimeIdentity.role_name]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["bootstrap", "check", "prune", "invalidate"])
    args = parser.parse_args()
    engine = None
    try:
        tenant = UUID(os.environ["CACHE_TENANT_ID"])
        if args.operation == "bootstrap":
            engine = create_database_engine()
            config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
            provision(engine, tenant, os.getenv("RUNTIME_DB_USER", "smartcache_app"), os.environ["RUNTIME_DB_PASSWORD"])
            print("Migrations applied; fictional tenant and restricted runtime account are ready. Credentials withheld.")
        else:
            from app.operations import runtime_engine, prune
            from app.database import session_scope
            engine = runtime_engine()
            if args.operation == "check":
                with session_scope(engine, tenant) as session:
                    if session.get(Tenant, tenant) is None:
                        raise ValueError("Runtime tenant binding does not match configuration")
                print("Restricted database access and configured tenant verified. No provider call made.")
            else:
                removed = prune(engine, tenant, invalidate=args.operation == "invalidate")
                print(f"Removed {removed} entries from the configured tenant only.")
    except Exception:
        # Do not dump SQL/password-bearing connection failures to the console.
        parser.exit(1, "Local operation failed. Check Docker, environment, administrator/runtime roles, and tenant binding. Credentials withheld.\n")
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    main()
