"""Read-only proof of the current restricted login's tenant boundary."""

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database import session_scope, set_tenant
from app.models import RuntimeIdentity, Tenant
from app.operations import check_runtime


def inspect_isolation(engine, tenant_id):
    """Check real database enforcement without exposing IDs, rows or credentials."""
    with session_scope(engine, tenant_id) as session:
        check_runtime(session.connection())
        company = session.get(Tenant, tenant_id)
        binding = session.scalar(select(RuntimeIdentity.tenant_id))
        if company is None or binding != tenant_id:
            raise SQLAlchemyError("Configured workspace binding is unavailable")
        company_name = company.name
        other_context = uuid4()
        while other_context == tenant_id:
            other_context = uuid4()
        set_tenant(session, other_context)
        # A real company row was visible above. Read it again using raw SQL
        # through the query, avoiding Session.get's in-memory identity cache.
        hidden = session.scalar(select(Tenant.id).where(Tenant.id == tenant_id)) is None
        if not hidden:
            raise SQLAlchemyError("Tenant boundary verification failed")
    return {
        "workspace_name": company_name,
        "checks": {
            "restricted_database_login": True,
            "forced_row_security": True,
            "server_owned_tenant": True,
            "wrong_context_access_blocked": True,
        },
        "protected_tables": 4,
        "verification": "Live read-only PostgreSQL checks",
        "provider_calls": 0,
        "scope": "This check covers one configured company. The separate comparison uses two public sample companies; private customer signup and authorization are not implemented.",
    }
